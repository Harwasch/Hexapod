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
from aiohttp import web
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


def test_launcher_only_starts_interactive_bash(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    life = Lifetime(300, 3600)
    monkeypatch.setattr(pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=123, pw_gid=456))
    launch = AsyncMock()
    launch.return_value.returncode = 0
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(terminal, "ready", AsyncMock())
    with patch.object(
        os,
        "read",
        side_effect=[b"fake-login", b"you've hit your \x1b[31msession limit", b""],
    ):
        socket = AsyncMock()
        asyncio.run(terminal.shell(socket, life, KIT))
    assert launch.await_count == 1
    assert launch.await_args is not None
    args, kwargs = launch.await_args
    assert args == ("/usr/bin/setsid", "--ctty", "/bin/bash", "--noprofile", "--norc", "-i")
    assert kwargs["cwd"] == Path("/work")
    assert kwargs["user"] == 123 and kwargs["group"] == 456
    assert kwargs["env"] == work.shell_environment(KIT)
    assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"]
    assert life.reason == "plan_limit"
    socket.send_bytes.assert_any_await(b"fake-login")
    assert "fake-login" not in caplog.text + str(capsys.readouterr())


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
            patch.object(terminal, "shell", new_callable=AsyncMock) as shell,
        ):
            await get("/shell", {**headers, "Origin": "https://sandbox.invalid"})
            shell.assert_awaited_once()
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
        patch.object(asyncio, "create_subprocess_exec") as launch,
    ):
        session.return_value.__aenter__.return_value = client
        asyncio.run(entry.main("run", 300, 3600))
        site.assert_called_once_with(runner.return_value, "0.0.0.0", 8080)
        assert runner.call_args.kwargs["access_log"] is None
        client.get.assert_called_once_with("https://storage.invalid/work", allow_redirects=False)
        assert supervise.await_args is not None
        assert supervise.await_args.args[1] == KIT
        launch.assert_not_called()
