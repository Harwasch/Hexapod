"""BUILD_RUNNER=modal: queueing a job spawns a Modal build container, never the Fly worker.

The Modal SDK is replaced by a fake function that records its spawns, and Fly's Machines
API by a transport that fails the test if it is called at all.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.config import Settings
from app.services import build_dispatch, worker_wake


class FakeCall:
    def __init__(self, n: int) -> None:
        self.object_id = f"fc-{n}"


class FakeFunction:
    def __init__(self, fail: bool = False) -> None:
        self.spawns: list[dict[str, Any]] = []
        self.fail = fail

    def spawn(self, **kwargs: Any) -> FakeCall:
        if self.fail:
            raise RuntimeError("modal down")
        self.spawns.append(kwargs)
        return FakeCall(len(self.spawns))


def modal_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "build_runner": "modal",
        "fly_api_token": "FlyV1 fm2_secret",
        "fly_app_name": "twin-api",
        "queue_check_url": None,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def no_fly() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Fly was called: {request.method} {request.url}")

    return httpx.MockTransport(handler)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeFunction:
    function = FakeFunction()
    looked_up: list[tuple[str, str, str | None]] = []

    def lookup(app_name: str, name: str, environment: str | None) -> FakeFunction:
        looked_up.append((app_name, name, environment))
        return function

    monkeypatch.setattr(build_dispatch, "_modal_lookup", lookup)
    function.looked_up = looked_up  # type: ignore[attr-defined]
    return function


def test_spawn_names_the_deployed_function_and_returns_call_ids(fake: FakeFunction) -> None:
    calls = build_dispatch.spawn(modal_settings(), count=3)
    assert calls == ["fc-1", "fc-2", "fc-3"]
    assert fake.spawns == [{"reason": "enqueue"}] * 3
    assert fake.looked_up == [("twin-builds", "run_build", None)]  # type: ignore[attr-defined]


def test_a_test_copy_spawns_its_own_app_in_its_own_environment(fake: FakeFunction) -> None:
    settings = modal_settings(build_modal_app="twin-builds-test", build_modal_environment="staging")
    build_dispatch.spawn(settings)
    assert fake.looked_up == [("twin-builds-test", "run_build", "staging")]  # type: ignore[attr-defined]


def test_spawn_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(app_name: str, name: str, environment: str | None) -> Any:
        raise ModuleNotFoundError("modal")

    assert build_dispatch.spawn(modal_settings(), lookup=missing) == []
    failing = FakeFunction(fail=True)
    assert build_dispatch.spawn(modal_settings(), lookup=lambda a, n, e: failing) == []
    assert build_dispatch.spawn(modal_settings(), count=0, lookup=missing) == []


def test_enqueue_spawns_one_container_and_leaves_fly_alone(fake: FakeFunction) -> None:
    wake = worker_wake.after_enqueue(modal_settings(), transport=no_fly())
    assert wake is None
    assert fake.spawns == [{"reason": "enqueue"}]


def test_enqueue_starts_the_queue_check_even_while_a_build_runs(fake: FakeFunction) -> None:
    pinged: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pinged.append(str(request.url))
        return httpx.Response(200)

    worker_wake.after_enqueue(
        modal_settings(queue_check_url="https://hc.example/abc"),
        transport=httpx.MockTransport(handler),
        running=lambda: True,
    )
    assert pinged == ["https://hc.example/abc/start"]
    assert fake.spawns == [{"reason": "enqueue"}]


def test_cancel_spawns_a_reaping_container(fake: FakeFunction) -> None:
    assert worker_wake.after_cancel(modal_settings(), transport=no_fly()) is None
    assert fake.spawns == [{"reason": "reap"}]


def test_research_stays_on_fly(fake: FakeFunction) -> None:
    listed: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        listed.append(request.url.path)
        return httpx.Response(200, json=[])

    worker_wake.after_enqueue(
        modal_settings(), process_group="research", transport=httpx.MockTransport(handler)
    )
    assert listed == ["/v1/apps/twin-api/machines"]
    assert fake.spawns == []


def test_fly_is_still_the_default(fake: FakeFunction) -> None:
    listed: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        listed.append(request.url.path)
        return httpx.Response(200, json=[])

    settings = modal_settings(build_runner="fly")
    assert Settings().build_runner == "fly"
    worker_wake.after_enqueue(
        settings, transport=httpx.MockTransport(handler), running=lambda: False
    )
    assert listed == ["/v1/apps/twin-api/machines"]
    assert fake.spawns == []


@pytest.mark.parametrize("call", [worker_wake.after_enqueue, worker_wake.after_cancel])
def test_the_fly_worker_takes_over_when_modal_cannot_be_reached(
    fake: FakeFunction, call: Any
) -> None:
    fake.fail = True
    started: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            started.append(request.url.path)
            return httpx.Response(200, json={})
        worker = {"fly_process_group": "worker"}
        return httpx.Response(
            200, json=[{"id": "m1", "state": "stopped", "config": {"metadata": worker}}]
        )

    call(modal_settings(), transport=httpx.MockTransport(handler))
    assert started == ["/v1/apps/twin-api/machines/m1/start"]
