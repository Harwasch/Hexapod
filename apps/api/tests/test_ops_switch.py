import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.config import Settings, get_settings
from app.main import app
from tests.test_organizations import api as api


def test_policy_runner(request: pytest.FixtureRequest, engine: Engine, api: TestClient) -> None:
    enabled = request.config.getoption("--tenant-rls")
    with engine.connect() as c:
        assert (
            c.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE oid='public.scenes'::regclass")
            )
            is enabled
        )
    assert Settings(_env_file=None).tenant_rls is enabled
    assert api.app.state.settings.tenant_rls is enabled  # type: ignore[attr-defined]
    assert app.state.settings.tenant_rls is enabled
    assert get_settings().tenant_rls is enabled
