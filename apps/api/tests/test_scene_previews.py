import base64
import secrets

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.config import get_settings


def test_tile_revisions(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "Studio"}).json()["id"]
    other = root + "/" + client.post(root, json={"name": "Other"}).json()["id"]
    element = {
        "id": "tile",
        "class": "spz",
        "layer": "photo",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [0] * 6,
        "evidenceRefs": ["frame"],
        "provenance": "inferred",
    }
    url = path + "/versions"
    body = {"op": "upsert", "element": element, "previewBase64": "!!!!", "expectedVersion": 0}
    assert client.post(url, json=body).status_code == 422
    body["previewBase64"] = base64.b64encode(b"cpu").decode()
    assert client.post(url, json=body).json()["version"] == 1
    assert client.post(url, json={"op": "version"}).status_code == 200
    assert client.post(url, json=body).status_code == 409
    body.update(expectedVersion=1, previewBase64=base64.b64encode(b"gpu").decode())
    assert client.post(url, json=body).json()["version"] == 3
    assert client.get(path + "/previews/1").content == b"cpu"
    assert client.get(other + "/previews/1").status_code == 404
    assert client.get(path + "/previews/3").content == b"gpu"
    snapshot = client.get(path + "/snapshot").json()
    assert snapshot["elements"][0]["version"] == 3
    assert "previewBase64" not in snapshot["elements"][0]
    monkeypatch.setattr(get_settings(), "api_write_token", secrets.token_hex())
    assert client.get(path + "/previews/3").status_code == 401


def test_rebuild_is_atomic_across_history_and_previews(client: TestClient) -> None:
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "Loft"}).json()["id"]
    element = {
        "id": "tile",
        "class": "spz",
        "layer": "photo",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [0] * 6,
        "evidenceRefs": ["frame"],
        "provenance": "inferred",
    }
    body = {"op": "upsert", "element": element, "previewBase64": "YQ==", "expectedVersion": 0}
    first = client.post(path + "/versions", json=body).json()
    batch = path + "/versions/batch"
    updated = dict(body, expectedVersion=1, previewBase64="Yg==")
    assert client.post(batch, json=[updated, updated]).status_code == 409
    assert client.get(path + "/previews/2").status_code == 404
    assert client.post(batch, json=[updated, {"op": "version"}]).status_code == 200
    past = client.get(path + "/snapshot", params={"at": first["effectiveAt"]}).json()
    assert past["elements"][0]["version"] == 1
    assert client.get(path + "/snapshot").json()["elements"][0]["version"] == 2
    assert client.get(path + "/previews/2").content == b"b"
