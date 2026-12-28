"""The Modal calls behind customer runs, against a fake SDK: no network, no credentials."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from app.config import Settings
from app.services import agent_machines as service

SCENE, RUN = uuid4(), uuid4()


class GoneError(Exception):
    pass


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    modal = MagicMock()
    modal.exception.NotFoundError = GoneError
    modal.Sandbox.create.return_value.object_id = "sb-first"
    modal.Secret.from_dict.side_effect = dict
    monkeypatch.setitem(sys.modules, "modal", modal)
    return modal


@pytest.fixture
def storage() -> MagicMock:
    return MagicMock()


def adapter(storage: MagicMock, url: str = "https://api.invalid") -> service.ModalMachines:
    settings = Settings(public_api_base=url, agent_machine_idle_min=17, agent_machine_max_hours=3)
    return service.ModalMachines(settings, storage)


def test_our_runner_gets_ids_and_never_a_key(sdk: MagicMock, storage: MagicMock) -> None:
    adapter(storage).spawn(SCENE, RUN)
    sdk.Function.from_name.assert_called_once_with("agent-cloud", "run_ours")
    sdk.Function.from_name.return_value.spawn.assert_called_once_with(str(SCENE), str(RUN))


def test_a_machine_gets_the_place_key_and_none_of_our_provider_keys(
    sdk: MagicMock, storage: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-pass")
    assert adapter(storage).start_claude(SCENE, RUN, "run-key", None) == "sb-first"
    sdk.Sandbox.create.assert_called_once_with(
        "python",
        "-I",
        "-m",
        "machine",
        str(RUN),
        "1020",
        "10800",
        app=sdk.App.lookup.return_value,
        image=sdk.Image.from_name.return_value,
        name=f"run-{RUN}",
        timeout=10800,
        cpu=2,
        memory=8192,
        workdir="/work",
        env={
            "WORLDOPS_URL": "https://api.invalid",
            "HOME": "/dev/shm/home",
            "CLAUDE_CONFIG_DIR": "/dev/shm/home/.claude",
        },
        secrets=[{"WORLDOPS_PLACE_KEY": "run-key"}],
    )
    storage.presign_get.assert_not_called()


def test_continuing_restores_only_the_work_folder(sdk: MagicMock, storage: MagicMock) -> None:
    storage.presign_get.return_value = "https://store.invalid/work"
    adapter(storage).start_claude(SCENE, RUN, "run-key", "saved/work")
    storage.presign_get.assert_called_once_with("saved/work", expires_in=300)
    params = sdk.Sandbox.create.call_args.kwargs
    assert params["secrets"] == [
        {"WORLDOPS_PLACE_KEY": "run-key", "RESTORE_URL": "https://store.invalid/work"}
    ]
    assert "snapshot" not in repr(sdk.mock_calls).lower()
    assert "volumes" not in params


def test_a_key_is_never_sent_over_plain_http(sdk: MagicMock, storage: MagicMock) -> None:
    with pytest.raises(service.MachineUnavailableError):
        adapter(storage, "http://api.invalid").start_claude(SCENE, RUN, "run-key", None)
    sdk.Sandbox.create.assert_not_called()


def test_a_failed_start_never_logs_the_key(
    sdk: MagicMock, storage: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    sdk.Sandbox.create.side_effect = RuntimeError("run-key")
    with pytest.raises(service.MachineUnavailableError) as error:
        adapter(storage).start_claude(SCENE, RUN, "run-key", None)
    assert "RuntimeError" in caplog.text
    assert "run-key" not in str(error.value) + caplog.text


def test_a_terminal_link_is_short_lived_and_bound_to_the_run(
    sdk: MagicMock,
    storage: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(service, "time", lambda: 1000)
    connect = sdk.Sandbox.from_id.return_value.create_connect_token
    connect.return_value = SimpleNamespace(url="https://sandbox.invalid", token="secret?&+")
    link = urlsplit(adapter(storage).terminal(RUN, "sb-example"))
    assert link.hostname == "sandbox.invalid"
    assert parse_qs(link.query) == {"_modal_connect_token": ["secret?&+"]}
    sdk.Sandbox.from_id.assert_called_once_with("sb-example")
    connect.assert_called_once_with(port=8080, user_metadata={"run": str(RUN), "expires": 1060})
    connect.side_effect = RuntimeError("secret?&+")
    with pytest.raises(service.MachineUnavailableError) as error:
        adapter(storage).terminal(RUN, "sb-example")
    assert "secret" not in str(error.value) + caplog.text


def test_stopping_a_machine_that_is_gone_succeeds(sdk: MagicMock, storage: MagicMock) -> None:
    machine = sdk.Sandbox.from_id.return_value
    adapter(storage).kill("sb-example")
    machine.terminate.assert_called_once_with()
    machine.terminate.side_effect = GoneError
    adapter(storage).kill("sb-example")
    machine.terminate.side_effect = RuntimeError
    with pytest.raises(service.MachineUnavailableError):
        adapter(storage).kill("sb-example")
