import math
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.api.place_keys_stub import issue
from app.config import get_settings
from app.services.model_edits import compose, rotate
from tests.modeling_fixtures import box, place, publish

QUARTER = [0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)]  # 90 degrees about z


def close(a: list[float], b: list[float]) -> bool:
    return all(math.isclose(x, y, abs_tol=1e-9) for x, y in zip(a, b, strict=True))


def test_compose_applies_offset_then_delta() -> None:
    first = [1, 0, 0, *QUARTER]
    both = compose([0, 2, 0, *QUARTER], first)
    # Point p: first R p + (1,0,0), then rotate again and add (0,2,0).
    p = (1.0, 0.0, 0.0)
    once = [a + b for a, b in zip(rotate(tuple(first[3:]), p), first[:3], strict=True)]  # type: ignore[arg-type]
    twice = [a + b for a, b in zip(rotate(tuple(QUARTER), once), [0, 2, 0], strict=True)]  # type: ignore[arg-type]
    direct = [a + b for a, b in zip(rotate(tuple(both[3:]), p), both[:3], strict=True)]  # type: ignore[arg-type]
    assert close(direct, twice)
    assert close(both, [0, 3, 0, 0, 0, 1, 0])
    assert close(compose([0, 0, 0, 0, 0, 0, -2], None), [0, 0, 0, 0, 0, 0, 1])


def test_edit_moves_hides_and_composes_without_rewriting_parts(client: TestClient) -> None:
    scene = place(client)
    url = scene + "/agent/versions"
    before = client.get(url + "/1").json()
    first = client.post(
        url + "/1/edits",
        json={
            "edits": [{"id": "lamp", "pose": [1, 0, 0, *QUARTER]}, {"id": "chair", "hidden": True}]
        },
    )
    assert first.is_success, first.text
    info = first.json()["version"]
    assert info["version"] == 2 and info["provenance"] == "edited"
    assert info["author"] == "owner" and info["reviewer"] is None
    assert info["score"] == before["score"] and sorted(info["changed"]) == ["chair", "lamp"]
    second = client.post(
        url + "/2/edits", json={"edits": [{"id": "lamp", "pose": [0, 2, 0, *QUARTER]}]}
    )
    assert second.is_success and second.json()["version"]["changed"] == ["lamp"]
    stored = {o["key"]: o for o in client.get(url + "/3").json()["objects"]}
    original = {o["key"]: o for o in before["objects"]}
    assert close(stored["lamp"]["offset"], [0, 3, 0, 0, 0, 1, 0])
    assert stored["lamp"]["parts"] == original["lamp"]["parts"]
    assert stored["lamp"]["meshBase64"] == original["lamp"]["meshBase64"]
    assert stored["lamp"]["edited"] == 3 and stored["chair"]["edited"] == 2
    assert stored["chair"]["hidden"] and stored["chair"]["offset"] is None
    elements = {e["id"]: e for e in client.get(scene + "/snapshot").json()["elements"]}
    lamp, chair = elements["agent:model:lamp"], elements["agent:model:chair"]
    assert lamp["provenance"] == "edited" and lamp["evidenceRefs"][-1] == "edit:3"
    assert (
        close(lamp["offset"], [0, 3, 0, 0, 0, 1, 0])
        and lamp["pose"] == original["lamp"]["parts"][0]["pose"]
    )
    assert chair["hidden"] is True and chair["evidenceRefs"][-1] == "edit:2"
    # Not judged: no samples or comparison of its own.
    assert client.get(url + "/3").json()["samples"] == []


def test_edit_refuses_stale_unknown_and_empty(client: TestClient) -> None:
    scene = place(client)
    url = scene + "/agent/versions"
    lamp = {"edits": [{"id": "lamp", "hidden": True}]}
    assert client.post(url + "/1/edits", json=lamp).is_success
    stale = client.post(url + "/1/edits", json=lamp)
    assert stale.status_code == 409 and stale.json()["code"] == "stale_version"
    again = client.post(url + "/2/edits", json=lamp)
    assert again.status_code == 409  # hiding a hidden object changes nothing
    unknown = client.post(url + "/2/edits", json={"edits": [{"id": "sofa", "hidden": True}]})
    assert unknown.status_code == 409 and unknown.json()["code"] == "unknown_object"
    twice = client.post(url + "/2/edits", json={"edits": [lamp["edits"][0]] * 2})
    assert twice.json()["code"] == "duplicate_edit"
    for bad in ({"id": "lamp"}, {"id": "lamp", "pose": [0] * 7}, {"id": "lamp", "hidden": "yes"}):
        assert client.post(url + "/2/edits", json={"edits": [bad]}).status_code == 422
    empty = empty_place(client)
    assert (
        client.post(empty + "/agent/versions/0/edits", json=lamp).json()["code"] == "stale_version"
    )


def empty_place(client: TestClient) -> str:
    return "/api/v1/scenes/" + str(
        client.post("/api/v1/scenes", json={"name": "Hall"}).json()["id"]
    )


def test_restore_copies_a_version_with_its_edits(client: TestClient) -> None:
    scene = place(client)
    url = scene + "/agent/versions"
    assert client.post(
        url + "/1/edits", json={"edits": [{"id": "lamp", "hidden": True}]}
    ).is_success
    restored = client.post(url + "/1/restore")
    assert restored.is_success and restored.json()["version"]["restored"] == 1
    assert {o["key"]: o["hidden"] for o in client.get(url + "/3").json()["objects"]} == {
        "lamp": False,
        "chair": False,
    }
    edited = client.post(url + "/2/restore").json()["version"]
    assert edited["version"] == 4 and edited["restored"] == 2
    assert client.get(url + "/4").json()["objects"] == client.get(url + "/2").json()["objects"]
    assert client.post(url + "/4/restore").status_code == 409  # empty diff
    assert client.post(url + "/9/restore").status_code == 404


def test_next_proposal_keeps_edits_and_stable_ids(client: TestClient) -> None:
    scene = place(client)
    url = scene + "/agent/versions"
    assert client.post(
        url + "/1/edits",
        json={"edits": [{"id": "lamp", "pose": [1, 0, 0, 0, 0, 0, 1], "hidden": False}]},
    ).is_success
    # The baseline the next run reads is the edited version.
    base = client.get(url + "/2").json()["objects"]
    assert close(next(o for o in base if o["key"] == "lamp")["offset"], [1, 0, 0, 0, 0, 0, 1])
    # A proposal cannot clear or invent edits: they ride along by key.
    proposed = [
        box("lamp", 99, offset=None),
        box("chair", 3, hidden=True, offset=[5, 5, 5, 0, 0, 0, 1]),
        box("table", 4, offset=[9, 0, 0, 0, 0, 0, 1]),
    ]
    accepted = publish(client, scene, proposed, parent=2, psnr=11, author="astra")
    assert accepted.is_success, accepted.text
    objects = {o["key"]: o for o in client.get(url + "/3").json()["objects"]}
    assert close(objects["lamp"]["offset"], [1, 0, 0, 0, 0, 0, 1])
    assert objects["lamp"]["edited"] == 2 and objects["lamp"]["parts"][0]["color"] == 99
    assert objects["chair"]["offset"] is None and not objects["chair"]["hidden"]
    assert objects["table"]["offset"] is None and objects["table"]["edited"] is None
    # Renaming an unchanged object would shed its edits: refused.
    renamed = [box("lamp", 99), box("chair", 3), dict(box("table", 4), key="desk")]
    refused = publish(client, scene, renamed, parent=3, psnr=12)
    assert refused.status_code == 409 and refused.json()["code"] == "unstable_id"


def test_edits_need_the_owner_token(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    scene = place(client)
    url = scene + "/agent/versions/1"
    sid = UUID(scene.rsplit("/", 1)[1])
    key, _ = issue(db, owner_id=uuid4(), scene_id=sid, scopes=["place:read", "model:propose"])
    db.commit()
    owner, agent = uuid4().hex, uuid4().hex
    monkeypatch.setattr(get_settings(), "api_write_token", owner)
    monkeypatch.setattr(get_settings(), "agent_write_token", agent)
    body = {"edits": [{"id": "lamp", "hidden": True}]}
    for path in ("/edits", "/restore"):
        assert client.post(url + path, json=body).status_code == 401
        place_key = client.post(url + path, json=body, headers={"Authorization": "Bearer " + key})
        assert place_key.status_code == 401
        worker = client.post(url + path, json=body, headers={"Authorization": "Bearer " + agent})
        assert worker.status_code == 403
    assert client.post(
        url + "/edits", json=body, headers={"Authorization": "Bearer " + owner}
    ).is_success


@pytest.mark.parametrize("pose", [[0, 0, 0, 0, 0, 0, 1], [1, 2, 3, *QUARTER]])
def test_identity_edit_round_trips(pose: list[float]) -> None:
    assert close(compose(pose, None), pose)


def test_only_model_objects_carry_edits(client: TestClient) -> None:
    scene = place(client)
    element = {
        "id": "chair",
        "class": "chair",
        "layer": "tiles",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [-1] * 3 + [1] * 3,
        "provenance": "edited",
        "evidenceRefs": [],
    }
    for extra in ({"hidden": True}, {"offset": [1, 0, 0, 0, 0, 0, 1]}):
        write = dict(op="upsert", element=dict(element, **extra))
        assert client.post(scene + "/versions", json=write).status_code == 422
    plain = client.post(scene + "/versions", json=dict(op="upsert", element=element))
    assert plain.is_success
    row = next(e for e in client.get(scene + "/snapshot").json()["elements"] if e["id"] == "chair")
    assert row["offset"] is None and row["hidden"] is False
