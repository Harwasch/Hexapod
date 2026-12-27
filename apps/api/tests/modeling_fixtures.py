"""A place with photo keyframes and one published agent version, through the runner's API."""

import base64
import hashlib
import io
import struct
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.models.account import FOUNDER_ACCOUNT_ID
from app.services import place_keys
from app.services.model_judge import JudgeRequest, JudgeResult, Region, Render

ROOT = "/api/v1/scenes"
POSE = [0, 0, 0, 0, 0, 0, 1]
BOUNDS = [-1] * 3 + [1] * 3


def keyframe(client: TestClient, scene: str, ref: str, preview: bytes | None = None) -> int:
    frame = {
        "id": ref,
        "pose": POSE,
        "bounds": BOUNDS,
        "layer": "photo",
        "class": "keyframe",
        "provenance": "observed",
        "evidenceRefs": [],
    }
    write: dict[str, Any] = dict(op="upsert", element=frame)
    if preview is not None:
        write |= dict(previewBase64=base64.b64encode(preview).decode(), expectedVersion=0)
    response = client.post(scene + "/versions", json=write)
    assert response.is_success, response.text
    return int(response.json()["version"])


def box(key: str, color: int = 17, **extra: Any) -> dict[str, Any]:
    part = dict(pose=POSE, size=[2] * 3, color=color)
    return dict(
        meshFormat="triangles-v1",
        meshBase64=base64.b64encode(bytes(48)).decode(),
        name=key,
        key=key,
        stage="small",
        bounds=BOUNDS,
        parts=[part],
        **extra,
    )


def publish(
    client: TestClient,
    scene: str,
    objects: list[dict[str, Any]],
    *,
    parent: int,
    psnr: float,
    author: str = "opus",
    evidence: tuple[str, ...] = ("kf:1",),
    held: tuple[str, ...] = ("kf:2",),
) -> Any:
    url = scene + "/agent"
    claim = dict(region="room", fingerprint=f"v{parent}", scan=None)
    lease = client.post(url + "/claim", json=claim).json()["lease"]["id"]
    before = dict(psnr=psnr - 1, lpips=0.5, depthMm=20)
    score = dict(before, psnr=psnr)
    draft = dict(
        lease=lease,
        parent=parent,
        author=author,
        reviewer="astra" if author == "opus" else "opus",
        approved=True,
        evidence=list(evidence),
        held=list(held),
        before=before,
        score=score,
        samples=[dict(ref=ref, before=before, repeat=before, score=score) for ref in held],
        objects=objects,
        source="code",
    )
    response = client.post(url + "/versions", json=draft)
    client.post(url + "/steps", json=dict(lease=lease, action="done"))
    return response


def agent_on(client: TestClient, scene: str, source: str = "api") -> None:
    """The person's yes: places start with the agent off (legal requirement B1)."""
    switch = client.put(scene + "/agent/enabled", json={"enabled": True, "source": source})
    assert switch.is_success, switch.text


def place(client: TestClient, objects: list[dict[str, Any]] | None = None) -> str:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, scene)
    for ref in ("kf:1", "kf:2"):
        keyframe(client, scene, ref)
    first = publish(client, scene, objects or [box("lamp"), box("chair", 3)], parent=0, psnr=10)
    assert first.is_success, first.text
    return str(scene)


def jpeg(color: tuple[int, int, int], size: tuple[int, int] = (4, 3)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def t2kf(color: tuple[int, int, int]) -> bytes:
    header = struct.pack("<4sHH4f", b"T2KF", 2, 2, 1.0, 1.0, 0.5, 0.5)
    return header + struct.pack("<4H", 1000, 1100, 1200, 1300) + jpeg(color)


def frames(client: TestClient, scene: str, held: int = 2, train: int = 3) -> dict[str, list[str]]:
    """Keyframes with real T2KF previews, `held` of them on the held-out side."""
    sides: dict[str, list[str]] = {"held": [], "train": []}
    for i in range(400):
        blob = t2kf((i % 256, i // 256, 7))
        side = "held" if hashlib.sha256(blob).digest()[0] % 4 == 0 else "train"
        if len(sides[side]) >= (held if side == "held" else train):
            continue
        ref = f"kf:{side}{len(sides[side])}"
        keyframe(client, scene, ref, blob)
        sides[side].append(ref)
        if len(sides["held"]) == held and len(sides["train"]) == train:
            return sides
    raise AssertionError("not enough frames")


def overlay() -> bytes:
    out = io.BytesIO()
    Image.new("L", (8, 6), 200).save(out, "PNG")
    return out.getvalue()


class FakeJudge:
    """Stands in for the Modal judge: one measured gain of `gain` dB on every held camera."""

    cents = 40
    available = True

    def __init__(self, gain: float = 1.0) -> None:
        self.gain = gain
        self.requests: list[JudgeRequest] = []

    def evaluate(self, request: JudgeRequest) -> JudgeResult:
        self.requests.append(request)
        before = {"psnr": 10.0, "lpips": 0.5, "depthMm": 20.0}
        score = dict(before, psnr=10.0 + self.gain)
        held = [f.id for f in request.held]
        return JudgeResult(
            before=before,
            score=score,
            samples=[dict(ref=ref, before=before, repeat=before, score=score) for ref in held],
            regions=[Region(bounds=[0, 0, 0, 1, 1, 1], psnr=9, lpips=0.6, depth_mm=30, overlay=0)],
            overlays=[overlay()],
            renders=[Render(ref=held[0], photo=jpeg((1, 2, 3)), render=jpeg((4, 5, 6)))],
        )


def issue(db: Session, *, scene_id: UUID, scopes: Iterable[str]) -> str:
    """A place key for one of our own places."""
    _, key = place_keys.issue(
        db, owner_id=FOUNDER_ACCOUNT_ID, scene_id=scene_id, label="test", scopes=list(scopes)
    )
    return key
