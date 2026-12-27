from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.base import utcnow
from app.services import place_retention
from tests.modeling_fixtures import POSE, box, place, publish
from tests.test_live_people import position

Row = dict[str, Any]


def setup(client: TestClient, patch: MonkeyPatch) -> tuple[str, str]:
    patch.setattr(get_settings(), "live_people", "owner")
    patch.setattr(get_settings(), "live_moved", "on")
    path = place(client, [dict(box("chair", movable=True), meshBase64=None)])
    sid = client.post(path + "/sensors", json=dict(kind="browser", name="camera")).json()["id"]
    cal = dict(intrinsics=[1] * 4, pose=POSE, quality=1, method="manual", registration="registered")
    assert client.put(path + f"/sensors/{sid}/calibration", json=cal).is_success
    return path, sid


def move(client: TestClient, path: str, sid: str, key: str = "chair") -> list[Row]:
    roster = client.get(path + "/sensors").headers
    assert roster["X-Live-Moved"] == "on"
    rows = {e["id"]: e for e in client.get(path + "/elements").json()}
    obj = rows["agent:model:" + key]
    old = rows.get("live-object:" + key)
    base = obj["box"]
    prev = old["pose"] if old else base["center"] + base["rotation"]
    x = prev[0] + 0.1
    pose = [x, *prev[1:]]
    ms = int(utcnow().timestamp() * 1000)
    stamp = datetime.fromtimestamp(ms / 1000, UTC).isoformat()
    refs = [f"{sid}:{ms - i}" for i in (1, 2, 0)]
    live = dict(
        key=key,
        box=base,
        agentVersion=int(roster["X-Live-Moved-Model"]),
        elementVersion=obj["version"],
        state="moved",
        since=stamp,
        lastSeen=stamp,
        confidence=0.9,
        calibrationVersion=1,
        solverVersion="floor-v1",
    )
    item = {
        "id": "live-object:" + key,
        "class": key,
        "pose": pose,
        "bounds": [x - 1, -1, -1, x + 1, 1, 1],
        "layer": "live-objects",
        "source": "live-object",
        "evidenceRefs": refs,
        "livePose": live,
        "provenance": "inferred",
    }
    payload = dict(
        source="live-object", previous=prev, current=pose, state="moved", evidenceRefs=refs
    )
    return [
        dict(
            op="upsert",
            expectedVersion=old["version"] if old else 0,
            element=item,
            effectiveAt=stamp,
        ),
        dict(
            op="event",
            event=dict(kind="object-pose", time=stamp, elementRefs=[item["id"]], payload=payload),
        ),
    ]


def test_policy_and_privacy(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_MOVED", "1")
    assert Settings().live_moved == "off" and Settings.model_fields["live_moved"].default == "off"
    path, sid = setup(client, monkeypatch)
    ops = move(client, path, sid)
    url = path + "/versions/batch"
    for name in ("live_people", "live_moved"):
        with monkeypatch.context() as patch:
            patch.setattr(get_settings(), name, "off")
            assert client.get(path + "/sensors").headers["X-Live-Moved"] == "off"
            assert client.post(url, json=ops).status_code == 403
    assert client.post(url, json=[position()]).is_success
    for attack in ("evidence", "payload", "revises", "ref", "url", "preview", "missing"):
        bad = deepcopy(ops)
        item, event = bad[0]["element"], bad[1]["event"]
        if attack == "evidence":
            item["evidenceRefs"][1] = "seen-track"
        elif attack == "payload":
            event["payload"]["peopleCount"] = 1
        elif attack == "revises":
            event["revises"] = sid
        elif attack == "ref":
            event["elementRefs"].append("seen-track")
        elif attack == "url":
            item["url"] = "seen-track"
        elif attack == "preview":
            bad[0]["previewBase64"] = "AAAA"
        else:
            bad.pop()
        assert client.post(url, json=bad).is_client_error, attack
    assert client.post(url, json=ops).is_success
    assert client.post(url, json=ops).status_code == 409
    stale = move(client, path, sid)
    for enabled in (False, True):
        assert client.put(path + "/agent/enabled", json={"enabled": enabled}).is_success
        assert client.post(url, json=stale).status_code == (409 if enabled else 403)
    assert not any(e["livePose"] for e in client.get(path + "/elements").json())


def test_replay_retention_and_edit_fence(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    path, sid = setup(client, monkeypatch)
    ops = move(client, path, sid)
    url = path + "/versions/batch"
    assert client.post(url, json=[position()]).is_success
    response = client.post(url, json=ops)
    assert response.is_success, response.text
    known = response.json()[-1]["createdAt"]
    stale = move(client, path, sid)
    with monkeypatch.context() as patch:
        later = utcnow() + timedelta(hours=25)
        patch.setattr(place_retention, "utcnow", lambda: later)
        assert place_retention.expire_people(db, 24, write=True) == 1
        db.commit()
    assert client.get(path + "/events").json()[-1]["kind"] == "object-pose"
    assert any(e["livePose"] for e in client.get(path + "/elements").json())
    edit = dict(id="chair", pose=[1, *POSE[1:]])
    assert client.post(path + "/agent/versions/1/edits", json={"edits": [edit]}).is_success
    assert client.post(url, json=stale).status_code == 409
    assert client.get(path + "/events").json()[-1]["payload"]["state"] == "retired"
    assert not any(e["livePose"] for e in client.get(path + "/elements").json())
    snapshot = client.get(path + "/snapshot", params={"at": known, "as_believed_at": known}).json()
    assert (
        next(e for e in snapshot["elements"] if e["livePose"])["pose"] == ops[0]["element"]["pose"]
    )
    assert client.post(url, json=move(client, path, sid)).is_success
    assert (
        next(e for e in client.get(path + "/elements").json() if e["layer"] == "agent/small")[
            "offset"
        ]
        == edit["pose"]
    )


def test_removed_key_never_relinks(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    path, sid = setup(client, monkeypatch)
    url = path + "/versions/batch"
    assert client.post(url, json=move(client, path, sid)).is_success
    stale = move(client, path, sid)
    other = dict(box("seat", movable=True), meshBase64=None)
    assert publish(client, path, [other], parent=1, psnr=11).is_success
    assert not any(e["livePose"] for e in client.get(path + "/elements").json())
    assert client.post(url, json=stale).status_code == 409
    assert client.post(url, json=move(client, path, sid, "seat")).is_success


def test_unsure_keeps_pose_and_clock(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    path, sid = setup(client, monkeypatch)
    ops = move(client, path, sid)
    url = path + "/versions/batch"
    result = client.post(url, json=ops).json()
    item = ops[0]["element"]
    live = item["livePose"]
    then = live["lastSeen"]
    stamp = utcnow().isoformat()
    ops[0].update(expectedVersion=result[0]["version"], effectiveAt=stamp)
    item.update(provenance="unknown")
    live.update(state="unsure", confidence=0)
    event = ops[1]["event"]
    event["time"] = stamp
    event["payload"].update(state="unsure", previous=item["pose"])
    live["lastSeen"] = stamp
    assert client.post(url, json=ops).status_code == 409
    live["lastSeen"] = then
    assert client.post(url, json=ops).is_success
    row = next(e for e in client.get(path + "/elements").json() if e["livePose"])
    assert row["pose"] == item["pose"]
    assert datetime.fromisoformat(row["livePose"]["lastSeen"]) == datetime.fromisoformat(then)
