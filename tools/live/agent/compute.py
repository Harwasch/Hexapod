"""Shared Modal dispatch and local functional tests. This module never deploys an app."""

import asyncio
import os
from collections.abc import Awaitable, Callable

import modal

from agent.analysis_tools import mesh, perceive, solve
from agent.evidence import Row
from agent.geometry import Frame
from agent.judge import evaluate
from agent.workspace import Blocked


def gradients(f: Frame, observations: Row) -> Row:
    """Soft Gaussian point projection with gradients for world XYZ and sRGB colour."""
    import torch
    import torch.nn.functional as nn

    device = "cuda" if torch.cuda.is_available() else "cpu"

    def tensor(data: object) -> torch.Tensor:
        return torch.as_tensor(data, dtype=torch.float32, device=device)

    xyz = tensor(observations["xyz"]).requires_grad_()
    colors = tensor(observations["colors"]).requires_grad_()
    if xyz.shape != colors.shape or not 1 <= len(xyz) <= 512 or xyz.shape[1:] != (3,):
        raise ValueError("expected 1-512 xyz and normalized RGB triples")
    local = (xyz - tensor(f.pose[:3])) @ tensor(f.rotation)
    z = local[:, 2:3]
    if (z <= 0).any():
        raise ValueError("points behind camera")
    uv = (local[:, :2] / z * tensor(f.k[:2]) + tensor(f.k[2:])) / tensor(f.image.shape[1::-1])
    grid = (torch.arange(64, device=device) + 0.5) / 64
    pixels = torch.cartesian_prod(grid, grid)[:, [1, 0]]
    weights = torch.exp(-0.5 * ((pixels[:, None, :] - uv) * 64).square().sum(2) - z.T)
    image = weights @ colors / (weights.sum(1, keepdim=True) + 1e-4)
    target = nn.interpolate(
        tensor(f.image.copy()).permute(2, 0, 1)[None] / 255, size=(64, 64), mode="area"
    )[0].permute(1, 2, 0)
    loss = (image.view_as(target) - target).square().mean()
    loss.backward()
    return {
        "mse": loss.item(),
        "xyzGradient": xyz.grad.tolist(),
        "colorGradient": colors.grad.tolist(),
    }


def dispatch(operation: str, data: Row) -> Row:
    if operation == "judge":
        return evaluate(**data)
    if operation == "perceive":
        return perceive(**data)
    if operation == "image3d":
        return mesh(data["f"])
    if operation == "fit":
        if data["kind"] == "differentiable":
            return gradients(data["f"], data["observations"])
        return solve(**data)
    raise ValueError("unsupported compute request")


def modal_plan(reserved: int, calls: int = 1) -> tuple[str, int]:
    """Validate the configured upper bound without contacting Modal or taking a lease."""
    name = os.getenv("AGENT_MODAL_APP", "").strip()
    try:
        limit = int(os.getenv("AGENT_MODAL_CALL_CENTS", "0"))
    except ValueError:
        raise Blocked("Modal unconfigured") from None
    if not name or not 1 <= limit <= 500:
        raise Blocked("Modal unconfigured")
    if reserved + calls * limit > 500:
        raise Blocked("scan budget exhausted")
    return name, limit


class Compute:
    def __init__(self, reserve: Callable[[int], Awaitable[None]], reserved: int = 0):
        self.reserve = reserve
        self.reserved = reserved
        self.cents = 0
        self.lock = asyncio.Lock()

    def check_judge(self) -> None:
        modal_plan(self.reserved + self.cents)

    async def __call__(self, operation: str, data: Row) -> Row:
        # No auto-deploy, retries or local quality fallback. A verified per-invocation
        # upper bound must cover cold start, transfer, GPU, CPU and memory.
        async with self.lock:
            # Parallel optional tools must leave room for the mandatory judge.
            calls = 1 if operation == "judge" else 2
            name, limit = modal_plan(self.reserved + self.cents, calls)
            await self.reserve(limit)
            self.cents += limit
        fn = modal.Function.from_name(name, "dispatch")
        return await fn.remote.aio(operation, data)
