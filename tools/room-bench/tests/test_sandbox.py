import asyncio
import json
import shutil
import socket
import ssl
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from conftest import scene_bytes

from room_bench import egress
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

    asyncio.run(asyncio.wait_for(exercise(), timeout=10))


@pytest.mark.parametrize("route", ["A", "C"])
def test_mounts(room: Path, tmp_path: Path, route: Route) -> None:
    job = prepare(room, tmp_path / "job", route)
    with TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as sock:
        path = Path(tmp) / "judge.sock"
        sock.bind(str(path))
        args = command(job, path, ["true"])
        assert "--unshare-all" in args and "--share-net" not in args and "--clearenv" in args
        assert args[args.index("--bind") + 1] == str(job.work)
        assert args.count("--bind") == 1
        assert str(job.judge) not in args and str(room) not in args
        assert "HTTPS_PROXY" not in args
        assert args[args.index("ROOM_ROUTE") + 1] == route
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
import json, socket, subprocess, os, sys
from pathlib import Path
assert not Path(sys.argv[1]).exists()
assert not Path(sys.argv[2]).exists()
assert not Path("/judge").exists()
assert not Path("/room/../judge").exists()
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
