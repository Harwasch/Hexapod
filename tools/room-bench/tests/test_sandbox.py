import asyncio
import json
import shutil
import socket
import ssl
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from conftest import scene_bytes

from room_bench import egress, sandbox
from room_bench.inputs import Route, prepare
from room_bench.judging import judging
from room_bench.sandbox import command


def client_hello(name: str) -> bytes:
    output = ssl.MemoryBIO()
    client = ssl.create_default_context().wrap_bio(ssl.MemoryBIO(), output, server_hostname=name)
    with pytest.raises(ssl.SSLWantReadError):
        client.do_handshake()
    return output.read()


def test_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exercise() -> None:
        sent = client_hello("api.anthropic.com")
        calls = []
        original = asyncio.open_connection

        async def fake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            received = await reader.readexactly(len(sent))
            writer.write(b"ok" if received == sent else b"bad")
            writer.close()

        async with (
            await asyncio.start_server(fake, "127.0.0.1", 0) as server,
            egress.proxy() as path,
        ):

            async def local(
                host: str, port: int
            ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
                calls.append((host, port))
                return await original(*server.sockets[0].getsockname())

            monkeypatch.setattr(asyncio, "open_connection", local)
            for name in (
                "other.invalid:443",
                "api.anthropic.com:80",
                "api.anthropic.com.other:443",
                "api.anthropic.com:443",
            ):
                reader, writer = await asyncio.open_unix_connection(path)
                writer.write(f"CONNECT {name} HTTP/1.1\r\n\r\n".encode())
                response = await reader.readuntil(b"\r\n\r\n")
                if name != "api.anthropic.com:443":
                    assert b"403" in response
                else:
                    assert b"200" in response
                    writer.write(client_hello("other.invalid"))
                    writer.write_eof()
                    assert await reader.read() == b""
                writer.close()
            assert not calls
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n" + sent)
            assert b"200" in await reader.readuntil(b"\r\n\r\n")
            assert await reader.read() == b"ok"
            writer.close()
            assert calls == [("api.anthropic.com", 443)]

    asyncio.run(asyncio.wait_for(exercise(), timeout=180))


@pytest.mark.parametrize("route", ["A", "C"])
def test_mounts(room: Path, tmp_path: Path, route: Route) -> None:
    job = prepare(room, tmp_path / "job", route)
    with TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as sock:
        path = Path(tmp) / "judge.sock"
        sock.bind(str(path))
        args = command(job, path, ["true"])
        assert "--unshare-all" in args and "--share-net" not in args and "--clearenv" in args
        assert args[args.index("--bind") + 1] == str(job.work)
        assert args.count("--bind") == 2
        assert args[args.index("ROOM_TOOL_LOG") + 1] == "/logs/tools.jsonl"
        assert "/tools/bin/solid" not in args
        assert str(job.judge) not in args and str(room) not in args
        assert "HTTPS_PROXY" not in args
        assert args[args.index("ROOM_ROUTE") + 1] == route
        assert ("/tools/bin/paint" in args) == (route == "C")
        assert ("/tools/bin/fit" in args) == (route == "C")
        assert ("/tools/room_bench/fit.py" in args) == (route == "C")
        with pytest.raises(ValueError, match="private"):
            command(job, job.judge, ["true"])


def require_bwrap() -> None:
    if not shutil.which("bwrap"):
        pytest.skip("bubblewrap is not installed")
    probe = subprocess.run(
        [
            "bwrap",
            "--unshare-all",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "/usr/bin/true",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if probe.returncode and (
        "namespace" in probe.stderr or "Operation not permitted" in probe.stderr
    ):
        pytest.skip("bubblewrap namespace unavailable: " + probe.stderr.split(",")[0])
    probe.check_returncode()


@pytest.mark.parametrize("route", ["A", "C"])
def test_inside(room: Path, tmp_path: Path, route: Route) -> None:
    require_bwrap()
    job = prepare(room, tmp_path / "job", route)
    (job.work / "room.glb").write_bytes(scene_bytes())
    (job.judge / "sentinel").write_text("private")
    script = """
import json, socket, subprocess, os, sys, re
from pathlib import Path
def neutral(value):
    return not re.search(r"simulat|(?<![a-z0-9])sim(?![a-z0-9])",value,re.I)
assert all(neutral(k) and neutral(v) for k,v in os.environ.items())
for root in ("/tools","/training","/room"):
    for path in Path(root).rglob("*"):
        assert neutral(str(path)),path
        if path.suffix in (".py",".json"):
            assert neutral(path.read_text()),path
assert not Path(sys.argv[1]).exists()
assert not Path(sys.argv[2]).exists()
assert not Path("/home").exists()
assert not Path("/usr/share/doc").exists()
assert not Path("/sys/class/drm").exists()
assert subprocess.check_output(["/bin/sh","-c","ls >/dev/null && sleep 0 && cat | sort | head -1"], input=b"b\\na\\n")==b"a\\n"
assert not Path("/judge").exists()
assert not Path("/room/../judge").exists()
assert Path("/tools/bin/paint").exists() == (os.environ["ROOM_ROUTE"] == "C")
assert Path("/tools/bin/fit").exists() == (os.environ["ROOM_ROUTE"] == "C")
for tool in ("overlaps","physics"):
    assert Path("/tools/bin",tool).exists() == (os.environ["ROOM_ROUTE"] == "C")
if os.environ["ROOM_ROUTE"] == "C":
    from room_bench import physics, overlaps
assert Path("/training/drafts").exists() == (os.environ["ROOM_ROUTE"] == "C")
assert len(json.loads(Path("/training/room.json").read_bytes())["frames"]) == 4
assert socket.if_nameindex() == [(1,"lo")]
with socket.socket() as s:
    s.settimeout(1)
    assert s.connect_ex(("192.0.2.1",443)) != 0
with socket.create_connection(("127.0.0.1",8080)) as s:
    s.sendall(b"CONNECT other.invalid:443 HTTP/1.1\\r\\n\\r\\n")
    assert b"403" in s.recv(128)
assert json.loads(subprocess.check_output(["check"]))["training"] == 4
print(subprocess.check_output(["propose"]).decode())
"""

    async def run() -> None:
        async with egress.proxy() as proxy:
            args = command(
                job,
                endpoint,
                ["python3", "-c", script, str(job.judge / "sentinel"), str(room)],
                https_socket=proxy,
            )
            child = await asyncio.create_subprocess_exec(
                *args, env={}, stdout=asyncio.subprocess.PIPE
            )
            stdout, _ = await child.communicate()
            assert child.returncode == 0 and json.loads(stdout)["kept"]

    with judging(job.judge) as endpoint:
        asyncio.run(run())


def test_headless_egl(room: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The namespace lacks /sbin/ldconfig and the unversioned developer symlinks."""
    job = prepare(room, tmp_path / "job", "A")
    monkeypatch.setattr(sandbox, "intel_render_node", lambda: None)
    with TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as sock:
        path = Path(tmp) / "judge.sock"
        sock.bind(str(path))
        args = command(job, path, ["true"])
    env = {args[i + 1]: args[i + 2] for i, a in enumerate(args) if a == "--setenv"}
    assert env["LIBGL_ALWAYS_SOFTWARE"] == "1"
    assert "--dev-bind" not in args
    script = """
import ctypes.util
from agent.rendering import _context
ctypes.util.find_library = lambda name: None
ctx = _context()
print(ctx.info["GL_RENDERER"])
ctx.release()
"""
    subprocess.run([sys.executable, "-c", script], env=env, check=True)


@pytest.mark.parametrize("route", ["A", "C"])
def test_only_render_device_and_runtime(
    room: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: Route
) -> None:
    job = prepare(room, tmp_path / "job", route)
    node = "/dev/dri/renderD128"
    monkeypatch.setattr(sandbox, "intel_render_node", lambda: Path(node))
    with TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as sock:
        endpoint = Path(tmp) / "judge.sock"
        sock.bind(str(endpoint))
        args = command(job, endpoint, ["true"])
    i = args.index("--dev-bind")
    assert args[i : i + 5] == ["--dev-bind", node, node, "--remount-ro", node]
    assert args.count("--dev-bind") == 1 and "LIBGL_ALWAYS_SOFTWARE" not in args
    allowed = {
        "/usr/bin": Path("/usr/bin"),
        "/lib64": Path("/lib64").resolve(),
        "/usr/lib/x86_64-linux-gnu": Path("/usr/lib/x86_64-linux-gnu"),
        "/usr/share/glvnd/egl_vendor.d/50_mesa.json": Path(
            "/usr/share/glvnd/egl_vendor.d/50_mesa.json"
        ),
        "/etc/fonts": Path("/etc/fonts"),
        "/etc/ld.so.cache": Path("/etc/ld.so.cache"),
        "/etc/ssl/certs/ca-certificates.crt": Path("/etc/ssl/certs/ca-certificates.crt"),
        "/opt/python": Path(sys.base_prefix).resolve(),
        "/opt/packages": Path(sysconfig.get_path("purelib")).resolve(),
        "/opt/blender": sandbox.BLENDER,
        "/opt/weights/" + sandbox.WEIGHTS: Path.home() / ".cache/torch" / sandbox.WEIGHTS,
        "/training": job.training,
        "/run/judge.sock": endpoint,
        "/tools/bin/check": sandbox.TOOLS / "tool",
        "/tools/bin/propose": sandbox.TOOLS / "tool",
    }
    allowed["/tools/room_bench/inputs.py"] = sandbox.TOOLS / "views.py"
    for name in ("__init__", "__main__", "model", "scores", "batch"):
        allowed[f"/tools/room_bench/{name}.py"] = sandbox.TOOLS / f"{name}.py"
    if route == "C":
        allowed["/tools/bin/fit"] = sandbox.TOOLS / "tool"
        allowed["/tools/bin/paint"] = sandbox.TOOLS / "tool"
        allowed["/tools/bin/overlaps"] = sandbox.TOOLS / "tool"
        allowed["/tools/bin/physics"] = sandbox.TOOLS / "tool"
        allowed["/tools/room_bench/scene.py"] = job.work.parent / "scene.py"
        assert (job.work.parent / "scene.py").read_bytes() == (
            sandbox.TOOLS.parents[1] / "sim/worldops_sim/scene.py"
        ).read_bytes()
        for name in ("editing", "fit", "paint", "dynamics", "overlaps", "physics"):
            allowed[f"/tools/room_bench/{name}.py"] = sandbox.TOOLS / f"{name}.py"
    for path in Path("/usr/bin").iterdir():
        if path.is_symlink() and path.is_file():
            target = path.resolve().parent
            if Path("/usr/lib") in target.parents and not target.is_relative_to(sandbox.LIB):
                allowed[str(target)] = target
    mounts = [(args[i + 2], Path(args[i + 1])) for i, opt in enumerate(args) if opt == "--ro-bind"]
    assert len(mounts) == len(allowed) and dict(mounts) == allowed
    assert args.count("--bind") == 2 and args[args.index("--bind") + 1] == str(job.work)
