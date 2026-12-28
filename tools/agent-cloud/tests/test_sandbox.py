import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import modal
import pytest

import cloud
from runner import sandbox


def test_only_kit_files_and_place_key_cross_boundary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secrets = {
        name: f"dummy-{name}"
        for name in [
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "AGENT_RUNNER_KEY",
            "MODAL_TOKEN_ID",
            "MODAL_TOKEN_SECRET",
            "MODAL_IDENTITY_TOKEN",
            "MODAL_TASK_ID",
            "MODAL_TASK_SECRET",
            "AWS_SECRET_ACCESS_KEY",
        ]
    }
    for key, value in secrets.items():
        monkeypatch.setenv(key, value)

    root = tmp_path / "agent-kit"
    root.mkdir()
    clean = ["AGENTS.md", "CLAUDE.md", "pyproject.toml", "worldops/cli.py", "agent/geometry.py"]
    for name in clean:
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("kit")
    dirty = [
        "../cloud.py",
        "scratch/client.py",
        "private.py",
        ".env",
        ".modal.toml",
        ".config/anthropic/credentials.json",
        ".venv/installed.py",
        "__pycache__/kit.pyc",
        "tests/test_env.py",
        "key.pem",
    ]
    for name in dirty:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(secrets))
    (root / "link.py").symlink_to(tmp_path / "cloud.py")

    monkeypatch.setattr(sandbox, "KIT", root)
    base = MagicMock()
    for method in ["apt_install", "add_local_dir", "workdir", "run_commands"]:
        getattr(base, method).return_value = base
    image = MagicMock()
    image.debian_slim.return_value = base
    monkeypatch.setattr(modal, "Image", image)
    fake = MagicMock()
    fake.create.aio = AsyncMock()
    monkeypatch.setattr(modal, "Sandbox", fake)
    key = "wo_pk_" + "p" * 43
    url = "https://api.example.org/api/v1/mcp"
    asyncio.run(sandbox.create(cloud.app, url, "https://storage.example.org", key))
    options = fake.create.aio.await_args.kwargs
    assert options["image"] is base and options["image"] is not cloud.image
    assert options["env"] == {"WORLDOPS_PLACE_KEY": key, "WORLDOPS_URL": url}
    assert options["secrets"] == [] and options["include_oidc_identity_token"] is False
    assert "volumes" not in options and "encrypted_ports" not in options
    assert options["timeout"] == 5400 + 120 and options["workdir"] == "/work"
    base.apt_install.assert_called_once_with("blender", "git", "npm")
    assert "three" in str(base.run_commands.call_args_list)
    assert "pip install /opt/agent-kit" in str(base.run_commands.call_args_list)
    base.add_local_dir.assert_called_once()
    added = base.add_local_dir.call_args
    assert added.args[0] == root and added.kwargs["copy"]
    files = {
        str(p.relative_to(root)): p.read_text()
        for p in root.rglob("*")
        if p.is_file() and not added.kwargs["ignore"](p.relative_to(root))
    }
    assert set(files) == set(clean)
    assert not any(value in str((files, options, base.mock_calls)) for value in secrets.values())
    assert not base.add_local_file.called and not base.add_local_python_source.called

    # Serialize locally with the pinned SDK. Even DNS defaults to deny with a final block.
    proto = options["outbound_policy"]._to_proto()
    allowed, fallthrough = proto.routes
    assert proto.tls_decryption.allowed
    assert set(allowed.https.domains) == {
        "api.example.org",
        "storage.example.org",
        "pypi.org",
        "files.pythonhosted.org",
        "registry.npmjs.org",
    }
    assert fallthrough.any.redirect.HasField("block")


@pytest.mark.parametrize(
    "url",
    [
        "https://*.r2.example",
        "http://api.example",
        "https://169.254.169.254/",
        "https://user:pass@evil.example",
        "https://host.example?key=xyz",
        "https://host.example:8080",
    ],
)
def test_invalid_network_configuration_fails_closed(url: str) -> None:
    with pytest.raises(ValueError):
        sandbox.host(url)


@pytest.mark.parametrize("key", ["fake-provider-key", "fake-service-key", "wo_pk_invalid"])
def test_another_credential_cannot_be_mistaken_for_place_key(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    fake = MagicMock()
    fake.create.aio = AsyncMock()
    monkeypatch.setattr(modal, "Sandbox", fake)
    monkeypatch.setattr(sandbox, "sandbox_image", MagicMock())
    with pytest.raises(ValueError, match="place key"):
        asyncio.run(
            sandbox.create(cloud.app, "https://api.example", "https://storage.example", key)
        )
    fake.create.aio.assert_not_awaited()
