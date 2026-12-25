"""The first visitor after a deploy or restart does not pay for the app's route tables.

FastAPI 0.14x builds each included router's matching table on the first request that
walks it: ~0.6 s of the first GET /scenes after start here, more on a shared-cpu-1x. The
lifespan walks every table once before the server takes traffic."""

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
def warm_client(db: Session) -> Iterator[TestClient]:
    app = create_app(get_settings().model_copy(update={"api_warm_routes": True}))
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
    assert client.app.state.settings.api_warm_routes is False  # type: ignore[attr-defined]
