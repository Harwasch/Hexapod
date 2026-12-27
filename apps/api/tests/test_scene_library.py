from uuid import uuid4

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.config import get_settings


def test_checked_instance_survives_a_move_and_keeps_its_evidence(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    root = "/api/v1/scenes"
    path = root + "/" + client.post(root, json={"name": "Home"}).json()["id"]
    library = path + "/library"
    chair = dict(
        name="chair",
        primitive="box",
        version=1,
        minSize=[0.3] * 3,
        maxSize=[2] * 3,
        articulation=[],
        physics={"massKg": 8},
    )
    classes = library + "/classes"
    assert client.post(classes, json={**chair, "minSize": [3] * 3}).status_code == 422
    assert client.post(classes, json=chair).status_code == 201
    assert client.post(classes, json=chair).status_code == 409
    assert client.post(classes, json={**chair, "version": 2}).status_code == 201
    assert client.get(classes + "/1/chair").json()["version"] == 1
    instance = dict(
        id=str(uuid4()),
        version=1,
        className="chair",
        classVersion=1,
        stage="big",
        pose=[0, 0, 0, 0, 0, 0, 1],
        size=[1] * 3,
        bounds=[-0.5] * 3 + [0.5] * 3,
        parts=[],
        color=123,
        appearance=[0.1, 0.3, 0.8],
        match="new class",
        confidence=0.9,
        before=0.5,
        score=0.6,
        properties={},
        simulated=True,
        evidence=[dict(frame="west:15", score=0.6, jpeg="/9j/AA==")],
    )
    url = library + "/instances"
    assert client.post(url, json={**instance, "classVersion": 3}).status_code == 404
    assert client.post(url, json=instance).json()["version"] == 1
    assert client.post(url, json=instance).status_code == 409
    moved = {
        **instance,
        "version": 2,
        "match": "changed",
        "pose": [2, 0, 0, 0, 0, 0, 1],
        "bounds": [1.5, -0.5, -0.5, 2.5, 0.5, 0.5],
    }
    assert client.post(url, json={**moved, "score": 0.49}).status_code == 422
    assert client.post(url, json=moved).json()["version"] == 2
    current = client.get(library).json()
    assert current["classes"][0]["version"] == 2
    assert current["instances"] == [moved]
    (element,) = client.get(path + "/snapshot").json()["elements"]
    assert element["layer"] == "library/big"
    assert element["id"] == "library:" + str(instance["id"])
    assert element["pose"] == moved["pose"]
    assert element["provenance"] == "inferred"
    assert client.get(path + "/" + element["evidenceRefs"][0]).json() == moved
    assert client.get(url + "/1/" + instance["id"]).json() == instance
    other = root + "/" + client.post(root, json={"name": "Office"}).json()["id"]
    assert client.get(other + "/library").json() == {"classes": [], "instances": []}
    monkeypatch.setattr(get_settings(), "api_write_token", "test")
    assert client.post(url, json=moved).status_code == 401
