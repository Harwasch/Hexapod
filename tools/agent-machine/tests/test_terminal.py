import asyncio
import json
import os
import pwd
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import make_mocked_request

import image
from machine import terminal, work
from machine.lifetime import Lifetime

KIT = {"WORLDOPS_PLACE_KEY": "test-place", "WORLDOPS_URL": "https://test.invalid"}


def test_image_has_stock_installer_kit_blender_and_no_sign_in_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sdk = MagicMock()
    monkeypatch.setitem(sys.modules, "modal", sdk)
    builder = sdk.Image.debian_slim.return_value
    for method in ("run_commands", "apt_install", "add_local_dir", "pip_install"):
        getattr(builder, method).return_value = builder
    image.machine_image()
    commands = str(sdk.mock_calls)
    assert "https://claude.ai/install.sh" in commands and "bash /tmp/install.sh" in commands
    assert "blender" in builder.apt_install.call_args.args
    assert "/opt/kit" in builder.pip_install.call_args.args
    assert "agent-kit" in commands
    assert "useradd -M -d /dev/shm/home" in commands
    env = work.shell_environment({**KIT, "ANTHROPIC_API_KEY": "secret", "RESTORE_URL": "secret"})
    assert env["HOME"] == str(work.HOME) == "/dev/shm/home"
    assert Path(env["CLAUDE_CONFIG_DIR"]).is_relative_to(work.HOME)
    assert set(env) == {
        "HOME",
        "CLAUDE_CONFIG_DIR",
        "USER",
        "SHELL",
        "TERM",
        "PATH",
        "LANG",
        *KIT,
    }
    assert not re.search(
        r"ANTHROPIC_|CLAUDE_CODE_|CLAUDE_AI_|AWS_|GOOGLE_|AZURE_|FOUNDRY_|BEDROCK|"
        r"managed-settings|apiKeyHelper|forceLogin|allowManaged|oauthToken|\.claude\.json|"
        r"block_network|allowlist|iptables|http_proxy|/etc/hosts|\.env\(|snapshot|logo",
        commands + repr(env),
        re.I,
    )


def test_fails_closed_on_disk_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(work, "HOME", tmp_path / "home")
    with pytest.raises(RuntimeError, match="tmpfs"):
        work.prepare_home(os.getuid(), os.getgid())
    assert not work.HOME.exists()


def test_launcher_only_starts_interactive_bash(monkeypatch: pytest.MonkeyPatch) -> None:
    life = Lifetime(300, 3600)
    monkeypatch.setattr(pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=123, pw_gid=456))
    launch = AsyncMock()
    launch.return_value.returncode = 0
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)

    async def exercise() -> None:
        app = terminal.application("run", life, KIT)
        app.freeze()
        await app.startup()
        await asyncio.wait_for(life.ended.wait(), 1)
        await app.shutdown()
        await app.cleanup()

    asyncio.run(exercise())
    assert launch.await_count == 1
    assert launch.await_args is not None
    args, kwargs = launch.await_args
    assert args == ("/usr/bin/setsid", "--ctty", "/bin/bash", "--noprofile", "--norc", "-i")
    assert kwargs["cwd"] == Path("/work")
    assert kwargs["user"] == 123 and kwargs["group"] == 456
    assert kwargs["env"] == work.shell_environment(KIT)
    assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"]
    assert life.reason is None


def test_verified_page_and_websocket_only() -> None:
    async def exercise() -> None:
        life = Lifetime(300, 3600)
        app = terminal.application("run", life, KIT)

        async def get(path: str, headers: dict[str, str]) -> web.StreamResponse:
            request = make_mocked_request("GET", path, headers=headers, app=app)
            return await (await app.router.resolve(request)).handler(request)

        for metadata in (
            "",
            "invalid",
            '{"run":"run","expires":0}',
            json.dumps({"run": "other", "expires": time.time() + 60}),
        ):
            with pytest.raises(web.HTTPForbidden):
                await get("/", {"X-Verified-User-Data": metadata})
        headers = {
            "X-Verified-User-Data": json.dumps({"run": "run", "expires": time.time() + 60}),
            "Host": "sandbox.invalid",
        }
        page = await get("/", headers)
        assert page.headers["Cache-Control"] == "no-store"
        assert page.headers["Referrer-Policy"] == "no-referrer"
        with pytest.raises(web.HTTPForbidden):
            await get("/shell", {**headers, "Origin": "https://other.invalid"})
        with (
            patch.object(web, "WebSocketResponse", return_value=AsyncMock()),
            patch.object(terminal.Terminal, "attach", new_callable=AsyncMock) as attach,
        ):
            await get("/shell", {**headers, "Origin": "https://sandbox.invalid"})
            attach.assert_awaited_once()
        life.stop("idle")
        with pytest.raises(web.HTTPForbidden):
            await get("/", headers)

    asyncio.run(exercise())


def test_fresh_entrypoint_restores_before_listening(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import zipfile

    from machine import __main__ as entry

    for key, value in KIT.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("RESTORE_URL", "https://storage.invalid/work")
    monkeypatch.setattr(pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=123, pw_gid=456))
    saved = io.BytesIO()
    with zipfile.ZipFile(saved, "w") as archive:
        archive.writestr("scene.json", '{"version":2}')
        archive.writestr(".claude.json", "old-login")
    client = MagicMock()
    response = client.get.return_value.__aenter__.return_value
    response.status = 200
    response.content = MagicMock()
    response.content.iter_chunked.return_value.__aiter__.return_value = [saved.getvalue()]
    monkeypatch.setattr(entry, "WORK", tmp_path)
    monkeypatch.setattr(entry, "restore", lambda data: work.restore(data, tmp_path))
    monkeypatch.setattr(entry, "prepare_home", MagicMock())
    monkeypatch.setattr(os, "chown", MagicMock())

    def listen(*args: object) -> AsyncMock:
        assert (tmp_path / "scene.json").read_text() == '{"version":2}'
        assert not (tmp_path / ".claude.json").exists()
        assert "RESTORE_URL" not in os.environ
        return AsyncMock()

    with (
        patch.object(entry, "ClientSession") as session,
        patch.object(web, "AppRunner", return_value=AsyncMock()) as runner,
        patch.object(web, "TCPSite", side_effect=listen) as site,
        patch.object(entry, "supervise", new_callable=AsyncMock) as supervise,
    ):
        session.return_value.__aenter__.return_value = client
        asyncio.run(entry.main("run", 300, 3600))
        site.assert_called_once_with(runner.return_value, "0.0.0.0", 8080)
        assert runner.call_args.kwargs["access_log"] is None
        client.get.assert_called_once_with("https://storage.invalid/work", allow_redirects=False)
        assert supervise.await_args is not None
        assert supervise.await_args.args[1] == KIT


def test_browser_scrollback_is_local_to_the_tab() -> None:
    script = terminal.ASSETS["/terminal.js"].read_text()
    assert "scrollback: 5000" in script
    assert "localStorage" not in script and "sessionStorage" not in script


def test_shell_exit_ends_machine_even_without_a_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exercise() -> None:
        life = Lifetime(300, 3600)
        app = terminal.application("run", life, KIT)
        exited = asyncio.Event()
        launch = AsyncMock()
        launch.return_value.wait.side_effect = exited.wait
        launch.return_value.returncode = 0
        monkeypatch.setattr(terminal, "ready", lambda fd: asyncio.Event().wait())
        monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
        monkeypatch.setattr(pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=123, pw_gid=456))
        app.freeze()
        await app.startup()
        launch.assert_awaited_once()
        assert not life.ended.is_set()
        exited.set()
        await asyncio.wait_for(life.ended.wait(), 1)
        assert life.reason is None
        await app.shutdown()
        await app.cleanup()
        launch.assert_awaited_once()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("data", "typed", "reason"),
    [
        (b"progress", False, "idle"),
        (b"you've hit your limit", False, "plan_limit"),
        (b"you've hit your limit", True, "idle"),
    ],
)
def test_output_extends_idle_and_limit_only_applies_at_idle(
    data: bytes,
    typed: bool,
    reason: str,
) -> None:
    life = Lifetime(300, 3600, started=0)
    session = terminal.Terminal(life, KIT)
    with (
        patch.object(terminal, "ready", new_callable=AsyncMock),
        patch.object(os, "read", side_effect=[data, asyncio.CancelledError()]),
        patch.object(time, "monotonic", return_value=220),
        pytest.raises(asyncio.CancelledError),
    ):
        asyncio.run(session.output())
    life.check(300)
    assert not life.ended.is_set()
    assert life.plan_limit_at == (None if data == b"progress" else 220)
    if typed:
        socket = AsyncMock()
        socket.__aiter__.return_value = [SimpleNamespace(type=WSMsgType.BINARY, data=b"y")]
        with (
            patch.object(terminal, "ready", new_callable=AsyncMock),
            patch.object(os, "write", return_value=1),
            patch.object(time, "monotonic", return_value=250),
        ):
            asyncio.run(session.keyboard(socket))
        assert life.plan_limit_at is None
        life.check(520)
        assert not life.ended.is_set()
    life.check(550)
    assert life.reason == reason


def test_reconnect_drops_detached_output_and_replaces_lingering_socket(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from collections.abc import AsyncIterator

    async def exercise() -> None:
        life = Lifetime(300, 3600)
        app = terminal.application("run", life, KIT)
        launch = AsyncMock()
        process = launch.return_value
        process.returncode = None
        exited = asyncio.Event()
        process.wait.side_effect = exited.wait
        process.kill = MagicMock(side_effect=exited.set)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
        monkeypatch.setattr(pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=123, pw_gid=456))
        chunks: asyncio.Queue[bytes] = asyncio.Queue()
        drained = asyncio.Event()
        current = b""

        async def readable(fd: int) -> None:
            nonlocal current
            drained.set()
            current = await chunks.get()

        async def emit(data: bytes) -> None:
            drained.clear()
            await chunks.put(data)
            await asyncio.wait_for(drained.wait(), 1)

        async def connect(ws: AsyncMock, attached: asyncio.Event, leave: asyncio.Event) -> None:
            async def messages() -> AsyncIterator[SimpleNamespace]:
                yield SimpleNamespace(type=WSMsgType.TEXT, data="[24,80]")
                attached.set()
                await leave.wait()

            ws.__aiter__.side_effect = messages
            headers = {
                "X-Verified-User-Data": json.dumps({"run": "run", "expires": time.time() + 60}),
                "Origin": "https://sandbox.invalid",
                "Host": "sandbox.invalid",
            }
            request = make_mocked_request("GET", "/shell", headers=headers, app=app)
            await (await app.router.resolve(request)).handler(request)

        first, old, new = AsyncMock(), AsyncMock(), AsyncMock()
        attached, leave = asyncio.Event(), asyncio.Event()
        with (
            patch.object(terminal, "ready", readable),
            patch.object(os, "read", lambda fd, n: current),
            patch.object(web, "WebSocketResponse", side_effect=[first, old, new]),
            patch("termios.tcgetwinsize", return_value=(24, 80)),
            patch("termios.tcsetwinsize") as resize,
        ):
            app.freeze()
            await app.startup()
            try:
                leave.set()
                await connect(first, attached, leave)
                process.kill.assert_not_called()
                await emit(b"fake-login")
                attached.clear()
                leave.clear()
                lingering = asyncio.create_task(connect(old, attached, leave))
                await asyncio.wait_for(attached.wait(), 1)
                await emit(b"old")
                attached.clear()
                replacement = asyncio.create_task(connect(new, attached, leave))
                await asyncio.wait_for(attached.wait(), 1)
                await emit(b"new")
                await asyncio.wait_for(lingering, 1)
                old.close.assert_awaited()
                leave.set()
                await replacement
                first.send_bytes.assert_not_awaited()
                old.send_bytes.assert_awaited_once_with(b"old")
                new.send_bytes.assert_awaited_once_with(b"new")
                process.kill.assert_not_called()
                assert not life.ended.is_set()
                launch.assert_awaited_once()
                sizes = [c.args[1] for c in resize.call_args_list]
                assert sizes == [(24, 80)] + [(25, 80), (24, 80)] * 3
            finally:
                exited.set()
                await app.shutdown()
                await app.cleanup()

    asyncio.run(exercise())
    assert "fake-login" not in caplog.text + str(capsys.readouterr())


def test_shutdown_cancels_blocked_send_and_drain() -> None:
    async def exercise() -> None:
        life = Lifetime(300, 3600)
        session = terminal.Terminal(life, KIT)
        socket = AsyncMock()
        sending = asyncio.Event()
        blocked = asyncio.Event()

        async def send(data: bytes) -> None:
            sending.set()
            await blocked.wait()

        socket.send_bytes.side_effect = send
        session.socket = socket
        with (
            patch.object(
                terminal, "ready", side_effect=[None, RuntimeError("drain still reading")]
            ),
            patch.object(os, "read", return_value=b"output"),
        ):
            drain = asyncio.create_task(session.output())
            await asyncio.wait_for(sending.wait(), 1)
            session.detach()
            drain.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(drain, 1)

    asyncio.run(exercise())


@pytest.mark.parametrize("saved", [True, False, OSError("disk full")])
def test_shell_hangup_saves_before_done_even_if_save_fails(saved: bool | OSError) -> None:
    from functools import partial

    from machine import lifetime

    life = Lifetime(300, 3600)
    session = terminal.Terminal(life, KIT)
    client = MagicMock()
    response = client.post.return_value.__aenter__.return_value
    response.status = 200
    response.raise_for_status = MagicMock()
    response.json.return_value = {"stop": True, "reason": None}

    beats_before_save: list[int] = []

    def save(kit: object) -> bool:
        beats_before_save.append(client.post.call_count)
        if isinstance(saved, OSError):
            raise saved
        return saved

    async def exercise() -> None:
        with (
            patch.object(terminal, "ready", new_callable=AsyncMock),
            patch.object(os, "read", return_value=b""),
        ):
            await session.output()
        assert life.ended.is_set()
        with patch.object(lifetime, "save", side_effect=save) as upload:
            await lifetime.supervise(life, KIT, partial(lifetime.beat, client, KIT), AsyncMock())
        upload.assert_called_once_with(KIT)
        assert beats_before_save == [0]
        client.post.assert_called_once()
        assert client.post.call_args.kwargs["json"] == {"state": "done"}

    asyncio.run(exercise())
