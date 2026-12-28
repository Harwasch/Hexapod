import io
import os
import subprocess
import tarfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from machine import work

KIT = {"WORLDOPS_PLACE_KEY": "fake-place", "WORLDOPS_URL": "https://api.invalid"}


def test_login_never_leaves_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    login = "fake-login-43957"
    home, config, disk = (tmp_path / name for name in ("home", "config", "work"))
    for path in (
        config / ".credentials.json",
        config / "settings.json",
        home / ".claude/.credentials.json",
        home / ".claude.json",
        home / ".config/claude/credentials.json",
        home / ".local/share/keyrings/login.keyring",
        home / "Library/Keychains/login.keychain-db",
        home / ".bash_history",
        disk / ".claude/.credentials.json",
        disk / ".claude.json",
        disk / ".env",
        disk / "login.keychain-db",
        disk / ".config/claude/auth",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(login)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.setenv(name, login)
    (disk / "scene.json").write_text("{}")
    meshes = disk / "meshes"
    meshes.mkdir()
    (meshes / "mesh.obj").write_text("v 0 0 0")
    (meshes / "link").symlink_to(home / ".claude.json")
    (meshes / "linked-tree").symlink_to(config)
    (disk / "linked-file").hardlink_to(home / ".claude.json")
    os.mkfifo(disk / "pipe")

    saved = io.BytesIO()
    with patch.object(subprocess, "run") as fake_kit:

        def archive(
            args: list[str], *, cwd: str, **kwargs: object
        ) -> subprocess.CompletedProcess[bytes]:
            assert args == ["/usr/local/bin/worldops", "save"]
            assert Path(cwd).parent == disk
            assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
            assert login not in repr(kwargs) and str(home) not in repr(kwargs)
            with zipfile.ZipFile(saved, "w") as bundle:
                for source in Path(cwd).rglob("*"):
                    if source.is_file():
                        bundle.write(source, source.relative_to(cwd))
            return subprocess.CompletedProcess(args, 0)

        fake_kit.side_effect = archive
        assert work.save({"ANTHROPIC_API_KEY": login, **KIT}, disk)
        fake_kit.assert_called_once()
    assert not list(disk.glob(".save-*"))
    assert login.encode() not in saved.getvalue()
    assert login not in caplog.text + str(capsys.readouterr())
    fresh = tmp_path / "new"
    work.restore(saved, fresh)
    assert {str(path.relative_to(fresh)) for path in fresh.rglob("*")} == {
        "scene.json",
        "meshes",
        "meshes/mesh.obj",
    }
    assert (fresh / "meshes/mesh.obj").read_text() == "v 0 0 0"


def test_restore_filters_login_paths_and_links(tmp_path: Path) -> None:
    saved = io.BytesIO()
    with tarfile.open(fileobj=saved, mode="w:gz") as tar:
        for name in ("notes.md", ".claude/credentials", "keys/login.keychain"):
            entry = tarfile.TarInfo(name)
            entry.size = 2
            tar.addfile(entry, io.BytesIO(b"ok"))
        link = tarfile.TarInfo("mesh")
        link.type = tarfile.SYMTYPE
        link.linkname = "/dev/shm/home"
        tar.addfile(link)
    work.restore(saved, tmp_path)
    assert list(tmp_path.iterdir()) == [tmp_path / "notes.md"]


@pytest.mark.parametrize("path", ["../../login", "/tmp/login", "bad/../../../passwd"])
def test_restore_refuses_escapes(path: str, tmp_path: Path) -> None:
    saved = io.BytesIO()
    with zipfile.ZipFile(saved, "w") as bundle:
        bundle.writestr(path, b"bad")
    with pytest.raises(ValueError, match="Invalid work archive"):
        work.restore(saved, tmp_path)
