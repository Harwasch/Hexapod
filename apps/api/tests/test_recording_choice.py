from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_privacy import P, fresh
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings


def test_public_choice(rights: TestClient, settings: Settings) -> None:
    path = P + "/capabilities"
    response = rights.get(path)
    assert response.is_success
    data = response.json()
    assert data["versions"] == {"recording": "1", "provider": "2", "openai": "", "drawProvider": ""}
    assert data["delete_on_web"] == "/scene.html?account=privacy"
    assert data["guestScans"] is False and data["dataExport"] and data["organizations"]
    assert set(data["purposes"]) == {"provider", "openai", "drawProvider"}
    assert "no-store" in response.headers["cache-control"]
    settings.recording_version = "next"
    assert rights.get(path).json()["versions"]["recording"] == "next"
    assert (
        rights.post("/api/v1/guest-scans", headers={"X-Recording-Consent": "1"}).status_code == 403
    )
    assert (
        path
        not in create_app(settings.model_copy(update={"data_export": False})).openapi()["paths"]
    )


def test_displayed(rights: TestClient, settings: Settings) -> None:
    h = fresh(rights)
    settings.openai_version = "initial"
    for name, field in [
        ("recording", "recording_version"),
        ("provider", "provider_version"),
        ("openai", "openai_version"),
    ]:
        version = getattr(settings, field)
        for surface in ("web", "phone"):
            action = {"type": name, "enabled": True, "surface": surface}
            assert not rights.post(P, headers=h, json=action).is_success
            assert rights.get(P, headers=h).json()["versions"][name] == version
            setattr(settings, field, "next")
            assert rights.post(P, headers=h, json={**action, "version": version}).status_code == 409
            setattr(settings, field, version)
        assert rights.post(P, headers=h, json={**action, "version": version}).is_success
