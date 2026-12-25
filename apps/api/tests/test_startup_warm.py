"""A started API is warm: the first visitor after a deploy or restart does not pay for the
app's route tables, and nobody pays for collecting its start-up heap.

FastAPI 0.14x builds each included router's matching table on the first request that
walks it: ~0.6 s of the first GET /scenes after start here, more on a shared-cpu-1x. The
lifespan walks every table once before the server takes traffic, then freezes the heap."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import routing
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.config import get_settings
from app.main import create_app


@pytest.fixture
def warm_client(db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # Not this test process's heap: freezing it would outlive the test.
    monkeypatch.setattr("gc.freeze", lambda: None)
    app = create_app(get_settings().model_copy(update={"api_warm_start": True}))
    app.dependency_overrides[_db] = lambda: db
    # Entering the client runs the lifespan, as uvicorn does before taking traffic.
    with TestClient(app) as client:
        yield client


def test_no_route_table_is_built_by_a_request(
    warm_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = warm_client
    built: list[str] = []
    original = routing._EffectiveRouteContext.from_api_route.__func__  # type: ignore[attr-defined]

    def counted(cls: Any, *args: Any, **kwargs: Any) -> Any:
        built.append(kwargs["original_route"].path)
        return original(cls, *args, **kwargs)

    monkeypatch.setattr(routing._EffectiveRouteContext, "from_api_route", classmethod(counted))
    for path in ("/api/v1/scenes", "/api/v1/sites", "/v1/scenes", "/api/v1/health/live"):
        client.get(path)
    assert built == []


def test_the_suite_starts_apps_without_building_them(client: TestClient) -> None:
    assert client.app.state.settings.api_warm_start is False  # type: ignore[attr-defined]


def test_the_start_freezes_what_it_loaded_so_collections_stay_short(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app's ~500,000 import-time objects sat in the oldest generation, and every full
    collection walked them: 130-180 ms each, every few requests on a place with a long
    history. Frozen after start, a full collection takes a few ms."""
    import gc

    frozen: list[int] = []
    monkeypatch.setattr(gc, "freeze", lambda: frozen.append(1))
    app = create_app(get_settings().model_copy(update={"api_warm_start": True}))
    app.dependency_overrides[_db] = lambda: db
    with TestClient(app):
        assert frozen == [1]
