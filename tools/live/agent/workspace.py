"""Only the training workspace crosses the namespace boundary. Never run job git on the host."""

import asyncio
import base64
import json
import os
import re
import socket
import stat
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp.abc import AbstractResolver

BLENDER = Path.home() / ".local/opt/blender-4.2.23-linux-x64"


def repo_root(module: Path) -> Path:
    """Repo root four levels up; shallow copies (the Modal image's /root/agent) clamp at /."""
    parents = module.resolve().parents
    return parents[min(3, len(parents) - 1)]


THREE = (repo_root(Path(__file__)) / "apps/web/node_modules/three").resolve()
LIMIT = 1_000_000
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")


class Blocked(Exception):
    """Only short, runner-defined reason codes reach the server."""


class PublicDNS(AbstractResolver):
    async def resolve(self, host: str, port: int = 0, family: int = 0) -> list[Any]:
        rows = await aiohttp.ThreadedResolver().resolve(host, port, socket.AddressFamily(family))
        if any(not ip_address(row["host"]).is_global for row in rows):
            raise ValueError("public hosts only")
        return list(rows)

    async def close(self) -> None:
        pass


async def download(url: str) -> bytes:
    # Resolve inside the connector to avoid DNS rebinding. No cookies or inherited proxy.
    from yarl import URL

    target = URL(url)
    if target.scheme != "https" or target.port != 443 or target.user or not target.host:
        raise ValueError("public HTTPS only")
    try:
        address = ip_address(target.host)
    except ValueError:
        if re.fullmatch(r"[0-9.]+", target.host):
            raise ValueError("ambiguous host") from None
    else:
        if not address.is_global:
            raise ValueError("public hosts only")
    async with (
        aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=PublicDNS()),
            timeout=aiohttp.ClientTimeout(total=20),
        ) as http,
        http.get(target, allow_redirects=False) as response,
    ):
        if response.status != 200:
            raise ValueError("use a direct download URL")
        content = bytearray()
        async for block in response.content.iter_chunked(65536):
            content.extend(block)
            if len(content) > 32 * 1024 * 1024:
                raise ValueError("download too large")
        return bytes(content)


class Workspace:
    def __init__(self, root: Path):
        self.root = root
        self.lock = asyncio.Lock()
        self.training: Path | None = None

    def command(self, script: str) -> list[str]:
        args = [
            "/usr/bin/bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--cap-drop",
            "ALL",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--setenv",
            "HOME",
            "/tmp",
            "--setenv",
            "PATH",
            "/opt/blender:/usr/bin:/bin",
            "--setenv",
            "OMP_NUM_THREADS",
            "1",
            "--setenv",
            "OPENBLAS_NUM_THREADS",
            "1",
        ]
        for path in ("/usr", "/bin", "/lib", "/lib64", "/etc/fonts", "/etc/ld.so.cache"):
            if Path(path).exists():
                args += ["--ro-bind", path, path]
        # Mount only the standard-library helpers and this job's training catalog.
        args += ["--setenv", "PYTHONPATH", "/helpers"]
        for helper in ("photo_patch.py", "scene_parts.py"):
            args += ["--ro-bind", str(Path(__file__).with_name(helper)), "/helpers/agent/" + helper]
        if self.training:
            args += ["--ro-bind", str(self.training), "/training"]
        return args + [
            "--ro-bind",
            str(Path(__file__).with_name("asset.py")),
            "/asset.py",
            "--ro-bind",
            str(BLENDER),
            "/opt/blender",
            "--ro-bind",
            str(THREE),
            "/node_modules/three",
            "--bind",
            str(self.root),
            "/job",
            "--chdir",
            "/job",
            "/bin/bash",
            "-c",
            script,
        ]

    async def execute(self, script: str) -> str:
        proc = await asyncio.create_subprocess_exec(
            *self.command(script),
            env={},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        assert proc.stdout
        result = bytearray()
        try:
            async with asyncio.timeout(60):
                while data := await proc.stdout.read(16384):
                    if len(result) < 65536:
                        result.extend(data)
                await proc.wait()
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode and (result.startswith(b"bwrap:") or proc.returncode < 0):
            raise Blocked("sandbox unavailable")
        return f"exit {proc.returncode}\n" + result.decode(errors="replace")

    async def checkpoint(self) -> None:
        out = await self.execute(
            "git add -A && git -c user.name=Worker -c user.email=worker@localhost "
            "commit --allow-empty -qm 'Checkpoint modeling step'"
        )
        if not out.startswith("exit 0\n"):
            raise Blocked("checkpoint failed")

    async def start(
        self, source: str, tasks: list[dict], objects: list[dict], note: str | None = None
    ) -> None:
        if not (await self.execute("git init -q")).startswith("exit 0\n"):
            raise Blocked("sandbox unavailable")
        for name, content in json.loads(source or "{}").items():
            self.write(name, base64.b64decode(content, validate=True))
        if not (self.root / "notes.md").exists():
            self.write("notes.md", b"")
        if note:
            prior = self.read("notes.md")
            separator = b"\n" if prior and not prior.endswith(b"\n") else b""
            self.write("notes.md", prior + separator + note.encode() + b"\n")
        self.write("tasks.json", json.dumps(tasks).encode())
        # Keep binary assets out of the 1 MB scene file and source snapshot.
        # Their authoritative copy is already in the reviewed model.
        rows = []
        for obj in objects:
            row = dict(obj)
            encoded = row.pop("meshBase64", None)
            if encoded:
                name = row["key"] + (".atx" if row.get("meshFormat") == "photo-v1" else ".tri")
                self.write(name, base64.b64decode(encoded, validate=True))
                row["mesh"] = name
                row.pop("parts", None)
                row.pop("bounds", None)
            rows.append(row)
        self.write("scene.json", json.dumps(rows).encode())
        await self.checkpoint()

    def write(self, name: str, data: bytes) -> None:
        if not FILE.fullmatch(name):
            raise ValueError("flat file name required")
        path = self.root / name
        path.unlink(missing_ok=True)
        with path.open("xb") as f:
            f.write(data)

    def read(self, name: str) -> bytes:
        if not FILE.fullmatch(name):
            raise ValueError("flat file name required")
        path = self.root / name
        meta = path.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > LIMIT:
            raise ValueError("expected a small regular file")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            return f.read(LIMIT + 1)

    def snapshot(self) -> str:
        # No pickle, symlinks, Git metadata, paths or executable archive extraction.
        files: dict[str, str] = {}
        total = 0
        for path in self.root.iterdir():
            if path.name in {"tasks.json", "scene.json"} or not FILE.fullmatch(path.name):
                continue
            if path.suffix not in {
                ".py",
                ".js",
                ".mjs",
                ".md",
                ".json",
                ".png",
                ".glb",
                ".jpg",
                ".usd",
            }:
                continue
            raw = self.read(path.name)
            total += len(raw)
            if total > LIMIT or len(files) >= 64:
                raise ValueError("source bundle too large")
            files[path.name] = base64.b64encode(raw).decode()
        return json.dumps(files)
