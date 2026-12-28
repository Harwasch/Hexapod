"""Run in either project. No database, real SDK, image build or credentials."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from app.services import agent_machines as service


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    modal = MagicMock()
    modal.Sandbox.create.return_value.object_id = "sb-first"
    modal.Secret.from_dict.side_effect = dict
    monkeypatch.setitem(sys.modules, "modal", modal)
    return modal


@pytest.fixture
def run() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        owner_id=uuid4(),
        status="starting",
        route="claude",
        save_key=None,
        sandbox_id=None,
    )


def start(run: SimpleNamespace, storage: MagicMock) -> str:
    return str(
        service.start_machine(
            run,
            settings=SimpleNamespace(agent_machine_idle_min=17, agent_machine_max_hours=3),
            place_key="run-key",
            worldops_url="https://example.invalid",
            storage=storage,
        )
    )


def test_launch_only_one_sandbox_with_kit_and_no_provider_settings(
    run: SimpleNamespace, sdk: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-pass")
    storage = MagicMock()
    run.sandbox_id = start(run, storage)
    assert run.sandbox_id == "sb-first"
    assert (service.MACHINE_CPU, service.MACHINE_MEMORY_MIB) == (2, 8192)
    with pytest.raises(service.MachineUnavailableError):
        start(run, storage)
    sdk.Sandbox.create.assert_called_once_with(
        "python",
        "-I",
        "-m",
        "machine",
        str(run.id),
        "1020",
        "10800",
        app=sdk.App.lookup.return_value,
        image=sdk.Image.from_name.return_value,
        name=f"run-{run.id}",
        timeout=10800,
        cpu=2,
        memory=8192,
        workdir="/work",
        env={
            "WORLDOPS_URL": "https://example.invalid",
            "HOME": "/dev/shm/home",
            "CLAUDE_CONFIG_DIR": "/dev/shm/home/.claude",
        },
        secrets=[{"WORLDOPS_PLACE_KEY": "run-key"}],
    )
    storage.presign_get.assert_not_called()
    sdk.Sandbox.create.return_value.exec.assert_not_called()


def test_continue_creates_fresh_machine_with_only_the_work_archive(
    run: SimpleNamespace, sdk: MagicMock
) -> None:
    storage = MagicMock()
    storage.presign_get.return_value = "https://store.invalid/work"
    run.save_key = "saved/work"
    sdk.Sandbox.create.return_value.object_id = "sb-new"
    assert start(run, storage) == "sb-new"
    storage.presign_get.assert_called_once_with(run.save_key, expires_in=300)
    params = sdk.Sandbox.create.call_args.kwargs
    assert params["secrets"] == [
        {"WORLDOPS_PLACE_KEY": "run-key", "RESTORE_URL": "https://store.invalid/work"}
    ]
    assert "snapshot" not in repr(sdk.mock_calls).lower()
    assert "volumes" not in params


def test_short_lived_link_is_bound_to_run_and_port(
    run: SimpleNamespace,
    sdk: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    run.status = "running"
    run.sandbox_id = "sb-example"
    monkeypatch.setattr(service, "time", lambda: 1000)
    sandbox = sdk.Sandbox.from_id.return_value
    sandbox.create_connect_token.return_value = SimpleNamespace(
        url="https://sandbox.invalid",
        token="secret?&+",
    )
    link = urlsplit(service.terminal_link(run, owner_id=run.owner_id))
    assert link.hostname == "sandbox.invalid"
    assert parse_qs(link.query) == {"_modal_connect_token": ["secret?&+"]}
    sdk.Sandbox.from_id.assert_called_once_with("sb-example")
    sandbox.create_connect_token.assert_called_once_with(
        port=8080, user_metadata={"run": str(run.id), "expires": 1060}
    )
    sandbox.create_connect_token.side_effect = RuntimeError("secret?&+")
    with pytest.raises(service.MachineUnavailableError) as error:
        service.terminal_link(run, owner_id=run.owner_id)
    assert "secret" not in str(error.value) + caplog.text
    service.stop_machine(run.sandbox_id)
    sandbox.terminate.assert_called_once_with()
    sandbox.exec.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"status": "paused"},
        {"status": "cancelled"},
        {"status": "starting"},
        {"route": "ours"},
        {"route": "computer"},
        {"owner_id": uuid4()},
        {"sandbox_id": None},
    ],
)
def test_no_link_for_wrong_owner_route_or_state(
    run: SimpleNamespace, sdk: MagicMock, change: dict[str, object]
) -> None:
    owner = run.owner_id
    run.sandbox_id = "sb-example"
    run.status = "running"
    vars(run).update(change)
    with pytest.raises(service.MachineUnavailableError):
        service.terminal_link(run, owner_id=owner)
    sdk.Sandbox.from_id.assert_not_called()


def test_a_machine_that_is_gone_counts_as_stopped(sdk: MagicMock) -> None:
    class GoneError(Exception):
        pass

    sdk.exception.NotFoundError = GoneError
    sandbox = sdk.Sandbox.from_id.return_value
    sandbox.terminate.side_effect = GoneError
    service.stop_machine("sb-example")
    sandbox.terminate.side_effect = RuntimeError
    with pytest.raises(service.MachineUnavailableError):
        service.stop_machine("sb-example")


def test_our_runner_gets_ids_and_never_a_key(sdk: MagicMock) -> None:
    scene, run_id = uuid4(), uuid4()
    service.spawn_ours(scene, run_id)
    sdk.Function.from_name.assert_called_once_with("agent-cloud", "run_ours")
    sdk.Function.from_name.return_value.spawn.assert_called_once_with(str(scene), str(run_id))
