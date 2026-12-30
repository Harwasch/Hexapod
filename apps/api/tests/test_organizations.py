from app.config import Settings
from app.main import create_app


def test_switch_keeps_legacy_surface() -> None:
    settings = Settings(_env_file=None)
    assert not settings.organizations
    assert "/api/v1/organizations" not in create_app(settings).openapi()["paths"]
    settings.organizations = True
    assert "/api/v1/organizations" in create_app(settings).openapi()["paths"]
