"""The only path from a model tool call to a process is Sandbox.exec."""

import base64
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import modal

from .money import CORES, GIB, LIMIT
from .providers import Call, Image

KIT = Path("/opt/agent-kit")
#: Outlives the work deadline by the final save.
SAVE = 120
TEXT_LIMIT = 16_384
IMAGE_LIMIT = 3 * 1024 * 1024


def with_kit(image: modal.Image, root: Path) -> modal.Image:
    def ignore(path: Path) -> bool:
        if any(
            p.startswith(".") or p in {"tests", "__pycache__", "build", "dist"} for p in path.parts
        ):
            return True
        if (root / path).is_symlink() or not (root / path).resolve().is_relative_to(root.resolve()):
            return True
        if len(path.parts) == 1:
            return path.name not in {"AGENTS.md", "CLAUDE.md", "pyproject.toml"}
        return path.parts[0] not in {"worldops", "agent"} or path.suffix != ".py"

    return image.add_local_dir(root, str(KIT), copy=True, ignore=ignore)


def sandbox_image() -> modal.Image:
    base = (
        modal.Image.debian_slim(python_version="3.12")
        .apt_install("blender", "git", "npm")
        .run_commands("mkdir -p /work && cd /work && npm install --ignore-scripts three")
    )
    return (
        with_kit(base, KIT)
        .run_commands(
            "python -m pip install /opt/agent-kit",
            "cp /opt/agent-kit/AGENTS.md /work/AGENTS.md",
        )
        .workdir("/work")
    )


def host(url: str) -> str:
    parts = urlsplit(url)
    name = parts.hostname or ""
    if (
        parts.scheme != "https"
        or name != parts.netloc
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", name)
    ):
        raise ValueError("Expected a single HTTPS host")
    return name


async def create(app: modal.App, url: str, storage: str, place_key: str) -> modal.Sandbox:
    if not re.fullmatch(r"wo_pk_[A-Za-z0-9_-]{43}", place_key):
        raise ValueError("Expected a run place key")
    domains = [host(url), host(storage), "pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]
    policy = modal.OutboundPolicy(
        allow_tls_decryption=True,
        routes=[modal.OutboundRoute.https(domains=domains), modal.OutboundRoute.any().block()],
    )
    return await modal.Sandbox.create.aio(
        app=app,
        image=sandbox_image(),
        workdir="/work",
        timeout=LIMIT + SAVE,
        cpu=(CORES, CORES),
        memory=(GIB * 1024, GIB * 1024),
        env={"WORLDOPS_URL": url, "WORLDOPS_PLACE_KEY": place_key},
        secrets=[],
        include_oidc_identity_token=False,
        outbound_policy=policy,
    )


@dataclass
class Workspace:
    box: modal.Sandbox
    key: str = field(repr=False)

    async def _read(self, *argv: str, limit: int) -> tuple[int, bytes]:
        proc = await self.box.exec.aio(
            *argv,
            workdir="/work",
            timeout=900,
            stderr=modal.stream_type.StreamType.DEVNULL,
            text=False,
        )
        buf = bytearray()
        async for chunk in proc.stdout:
            buf.extend(chunk[: limit + 1 - len(buf)])
            if len(buf) > limit:
                break
        return await proc.wait.aio(), bytes(buf)

    async def text(self, command: str) -> str:
        # Limit output inside the sandbox too, before Modal transports it.
        code, data = await self._read(
            "bash",
            "-c",
            'bash -c "$1" 2>&1 | head -c "$2"; exit "${PIPESTATUS[0]}"',
            "shell",
            command,
            str(TEXT_LIMIT + 1),
            limit=TEXT_LIMIT,
        )
        out = data.decode(errors="replace").replace(self.key, "[redacted]")
        if len(data) > TEXT_LIMIT:
            out += "\n[truncated]"
        return f"exit {code}\n{out}"

    async def notes(self) -> str:
        return "\nWorkspace notes.md\n" + await self.text("cat notes.md")

    async def execute(self, call: Call) -> str | Image:
        if call.name == "shell" and isinstance(cmd := call.args.get("command"), str):
            return await self.text(cmd)
        if call.name == "view_image" and isinstance(path := call.args.get("path"), str):
            code, data = await self._read(
                "head", "-c", str(IMAGE_LIMIT + 1), "--", path, limit=IMAGE_LIMIT
            )
            if code or len(data) > IMAGE_LIMIT or self.key.encode() in data:
                return "Cannot read image. Use a file under 3 MiB."
            if data.startswith(b"\x89PNG\r\n\x1a\n"):
                return Image("image/png", base64.b64encode(data).decode())
            if data.startswith(b"\xff\xd8\xff"):
                return Image("image/jpeg", base64.b64encode(data).decode())
            return "Use PNG or JPEG."
        return "Invalid tool or arguments."
