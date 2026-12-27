import base64
import math
import struct
import zlib
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.config import get_settings
from tests.modeling_fixtures import agent_on

ROOT = "/api/v1/scenes"


def test_leased_review_and_history(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, scene)
    url = scene + "/agent"
    task = client.post(url + "/tasks", json={"text": "Adjust lamp"}).json()["tasks"][0]["id"]
    claim = dict(region="west", fingerprint="first", scan=None, task=task)
    lease = client.post(url + "/claim", json=claim).json()["lease"]["id"]
    assert client.post(url + "/claim", json=claim).status_code == 409
    reserve = dict(lease=lease, action="reserve", reserveCents=300)
    assert client.post(url + "/steps", json=reserve).status_code == 200
    assert client.post(url + "/steps", json=reserve).status_code == 409
    pose = [0, 0, 0, 0, 0, 0, 1]
    bounds = [-1] * 3 + [1] * 3
    for ref in ("kf:1", "kf:2"):
        frame = {
            "id": ref,
            "pose": pose,
            "bounds": bounds,
            "layer": "photo",
            "class": "keyframe",
            "provenance": "observed",
            "evidenceRefs": [],
        }
        assert client.post(scene + "/versions", json=dict(op="upsert", element=frame)).is_success
    part = dict(pose=pose, size=[2] * 3, color=17)
    box = dict(
        meshFormat="triangles-v1",
        meshBase64=base64.b64encode(bytes(48)).decode(),
        name="floor",
        key="floor",
        stage="shell",
        bounds=bounds,
        parts=[part],
    )
    header = struct.pack("<4s4H11d", b"ATX1", 2, 2, 2, 2, *pose, 2, 2, 1, 1)
    grid = header + struct.pack("<4HB", 1000, 1000, 1000, 1000, 3)
    patch = grid + zlib.compress(bytes(range(12)))
    lamp = dict(
        box,
        key="lamp",
        stage="small",
        name="lamp",
        meshFormat="photo-v1",
        meshBase64=base64.b64encode(patch).decode(),
    )
    before = dict(psnr=9, lpips=0.5, depthMm=20)
    score = dict(before, psnr=10)
    draft = dict(
        lease=lease,
        parent=0,
        author="opus",
        reviewer="astra",
        approved=True,
        evidence=["kf:1"],
        held=["kf:2"],
        before=before,
        score=score,
        samples=[dict(ref="kf:2", before=before, repeat=before, score=score)],
        objects=[box, lamp],
        source="code",
    )
    versions = url + "/versions"
    for update in (
        dict(reviewer="opus"),
        dict(approved=False),
        dict(held=["kf:1"]),
        dict(score=before),
        dict(score=dict(score, lpips=0.51)),
        dict(score=dict(score, depthMm=21)),
    ):
        proposal = {**draft, **update}
        proposal["samples"] = [
            dict(ref="kf:2", before=before, repeat=before, score=proposal["score"])
        ]
        assert client.post(versions, json=proposal).status_code == 409
    for bad in (
        patch[:-1],
        patch + b"x",
        grid + zlib.compress(bytes(100_000)),
        grid[:-1] + b"\x04" + patch[len(grid) :],
        bytes(48),
    ):
        invalid = dict(lamp, meshBase64=base64.b64encode(bad).decode())
        assert client.post(versions, json=dict(draft, objects=[invalid])).status_code == 422
    # Disable between review and publication, then re-enable without a worker step.
    assert client.put(url + "/enabled", json={"enabled": False}).is_success
    refused = client.post(versions, json=draft)
    assert refused.status_code == 409 and refused.json()["code"] == "agent_disabled"
    assert client.put(url + "/enabled", json={"enabled": True}).is_success
    assert client.post(versions, json=draft).status_code == 409
    lease = client.post(url + "/claim", json=claim).json()["lease"]["id"]
    draft["lease"] = lease
    response = client.post(versions, json=draft)
    assert response.is_success
    first = response.json()
    revision = first["revisions"][0]["version"]
    assert client.get(f"{scene}/previews/{revision}").content == bytes(48)
    assert first["version"]["changed"] == ["floor", "lamp"]
    assert client.post(versions, json=draft).status_code == 409
    touches = dict(
        draft,
        author="astra",
        reviewer="opus",
        objects=[box],
        parent=1,
        before=score,
        score=dict(score, lpips=0.4),
    )
    # Same held camera. A single camera can measure repeat noise only.
    repeat = dict(score, psnr=11)
    for candidate in (score, repeat, dict(score, psnr=12, depthMm=21)):
        samples = [dict(ref="kf:2", before=score, repeat=repeat, score=candidate)]
        assert (
            client.post(versions, json=dict(touches, score=candidate, samples=samples)).status_code
            == 409
        )
    candidate = dict(score, psnr=9, lpips=0.4)  # loss at the noise boundary, gain elsewhere
    samples = [dict(ref="kf:2", before=score, repeat=repeat, score=candidate)]
    accepted = client.post(versions, json=dict(touches, score=candidate, samples=samples))
    assert accepted.status_code == 200
    assert accepted.json()["revisions"][0]["op"] == "remove"
    compared = client.get(versions + "/2").json()["comparison"]
    assert compared["psnr"]["verdict"] == "within" and compared["psnr"]["noise"] == 1
    assert compared["lpips"]["verdict"] == "gain"
    tasks = client.post(
        url + "/steps", json=dict(lease=lease, action="done", scheduleSeconds=180)
    ).json()["tasks"]
    assert len(tasks) == 1 and tasks[0]["id"] != task and tasks[0]["region"] == "west"
    assert client.post(url + "/claim", json=dict(claim, task=tasks[0]["id"])).status_code == 409
    assert client.post(url + "/claim", json=claim).status_code == 409
    restored_version = client.post(url + "/rollback/1").json()["version"]
    assert restored_version["version"] == 3
    assert restored_version["comparison"] == first["version"]["comparison"]
    historical = client.get(versions + "/1")
    assert historical.is_success, historical.text
    unedited: dict[str, Any] = {
        "offset": None,
        "hidden": False,
        "edited": None,
        "pinned": [],
        "class": None,
        "movable": None,
        "material": None,
        "hinge": None,
    }
    assert historical.json()["objects"] == [dict(box, **unedited), dict(lamp, **unedited)]
    lamp_id = "agent:model:lamp"
    assert client.post(scene + "/versions", json={"op": "remove", "id": lamp_id}).status_code == 422
    items = client.get(scene + "/snapshot").json()["elements"]
    restored = next(e for e in items if e["id"] == lamp_id)
    assert restored["parts"] == [part]
    assert restored["evidenceRefs"] == ["agent/photo-v1", "kf:1"]
    assert client.get(f"{scene}/previews/{restored['version']}").content == patch
    assert client.delete(scene).is_success
    assert client.get(versions + "/1").status_code == 404
    assert client.post(scene + "/restore").is_success
    assert client.get(versions + "/1").json() == historical.json()
    monkeypatch.setattr(get_settings(), "api_write_token", str(uuid4()))
    assert client.get(url).status_code == 401
    assert client.post(url + "/tasks", json={"text": "bad"}).status_code == 401


def test_stop_fences_in_flight_work(client: TestClient) -> None:
    scan = str(uuid4())
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Place", "scanId": scan}).json()["id"]
    agent_on(client, scene)
    url = scene + "/agent"
    claim = dict(region="east", fingerprint="first", scan=scan)
    lease = client.post(url + "/claim", json=claim).json()["lease"]["id"]
    assert client.post(ROOT + "/phone/" + scan + "/stop").is_success
    step = dict(lease=lease, action="building")
    assert client.post(url + "/steps", json=step).status_code == 409
    assert client.post(
        scene + "/build", json=dict(scanId=scan, quality="fast", keepImproving=True)
    ).is_success
    assert client.post(url + "/steps", json=step).is_success
    blocked = client.post(url + "/steps", json=dict(step, action="blocked", reason="quota")).json()
    assert blocked["retryAt"] and not blocked["completed"]


def test_agent_claim_uses_only_visible_visits(client: TestClient) -> None:
    scan = str(uuid4())
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Room", "scanId": scan}).json()["id"]
    agent_on(client, scene)
    assert client.post(ROOT + "/phone/" + scan + "/stop").is_success
    assert client.delete(scene + "/scans/" + scan).is_success
    assert client.get(scene + "/snapshot").json()["scans"] == []
    claim = dict(region="east", fingerprint="first", scan=None)
    assert client.post(scene + "/agent/claim", json=claim).is_success


def test_agent_namespace_requires_model_publication(client: TestClient) -> None:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, scene)
    element = {
        "id": "ordinary",
        "class": "chair",
        "layer": "tiles",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [-1] * 3 + [1] * 3,
        "provenance": "inferred",
        "evidenceRefs": ["agent/photo-v1"],
    }
    for key, layer in (
        ("ordinary", "agent/shell"),
        ("chair", "agent/big"),
        ("agent:seat", "agent/small"),
        ("person", "agent/movers"),
        ("other", "agent/future"),
        ("scene", "agent"),
        ("agent:model:seat", "tiles"),
    ):
        write = dict(op="upsert", element=dict(element, id=key, layer=layer))
        assert client.post(scene + "/versions", json=write).status_code == 422
        batch = [dict(op="upsert", element=element), write]
        assert client.post(scene + "/versions/batch", json=batch).status_code == 422
    assert client.get(scene + "/versions").json() == []
    assert client.get(scene + "/elements").json() == []


def test_legacy_script_rows_are_hidden_even_in_replay(client: TestClient, db: Session) -> None:
    from app.models.scene import Element

    scene = ROOT + "/" + client.post(ROOT, json={"name": "Legacy"}).json()["id"]

    agent_on(client, scene)
    item = {
        "id": "agent:shell:5",
        "class": "wall",
        "layer": "tiles",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [-1] * 3 + [1] * 3,
        "provenance": "inferred",
        "evidenceRefs": [],
    }
    revision = client.post(scene + "/versions", json=dict(op="upsert", element=item)).json()
    # Simulate a row written before the namespace was reserved.
    row = db.get(Element, (UUID(scene.rsplit("/", 1)[1]), item["id"], revision["version"]))
    assert row
    row.data = dict(row.data, layer="agent/shell")
    db.commit()
    assert client.get(scene + "/elements").json() == []
    replay = client.get(scene + "/snapshot", params={"at": revision["effectiveAt"]})
    assert replay.json()["elements"] == []
    assert len(client.get(scene + "/versions").json()) == 1


def test_agent_switch_is_per_place_and_revokes_work(client: TestClient) -> None:
    place = client.post(ROOT, json={"name": "Desk"}).json()
    other = client.post(ROOT, json={"name": "Hall"}).json()
    scene = ROOT + "/" + place["id"]
    agent = scene + "/agent"
    switch = agent + "/enabled"
    # Off until the person says yes (legal requirement B1).
    assert client.get(switch).json() == {"enabled": False, "consentAt": None, "consentSource": None}
    assert not place["agentEnabled"] and not client.get(agent).json()["agentEnabled"]
    refused = client.post(agent + "/claim", json=dict(region="west", fingerprint="o", scan=None))
    assert refused.status_code == 409 and refused.json()["code"] == "agent_disabled"
    yes = client.put(switch, json={"enabled": True, "source": "simulator"}).json()
    assert yes["enabled"] and yes["consentSource"] == "simulator" and yes["consentAt"]
    assert place["agentEnabled"] is False and client.get(agent).json()["agentEnabled"]
    agent_on(client, ROOT + "/" + other["id"])
    task = client.post(agent + "/tasks", json={"text": "Lamp"}).json()["tasks"][0]["id"]
    claim = dict(region="west", fingerprint="one", scan=None, task=task)
    lease = client.post(agent + "/claim", json=claim).json()["lease"]["id"]
    step = dict(lease=lease, action="reserve", reserveCents=25)
    assert client.post(agent + "/steps", json=step).is_success
    withdrawn = client.put(switch, json={"enabled": False, "source": "web"}).json()
    assert not withdrawn["enabled"] and withdrawn["consentSource"] == "web"
    assert client.get(switch).json() == withdrawn
    assert client.get(scene).json()["agentEnabled"] is False
    enabled = {row["id"]: row["agentEnabled"] for row in client.get(ROOT).json()}
    assert enabled == {place["id"]: False, other["id"]: True}
    for path, body in (
        ("/claim", claim),
        ("/steps", step),
        ("/steps", dict(step, action="blocked")),
    ):
        refused = client.post(agent + path, json=body)
        assert refused.status_code == 409
        assert refused.json()["code"] == "agent_disabled"
    state = client.get(agent).json()
    assert not state["agentEnabled"] and state["lease"] is None and state["retryAt"] is None
    assert state["reservedCents"] == {place["id"]: 25}
    assert not state["completed"] and state["tasks"][0]["id"] == task
    assert client.put(switch, json={"enabled": True}).json()["consentSource"] == "api"
    assert client.post(agent + "/steps", json=step).status_code == 409
    resumed = client.post(agent + "/claim", json=claim).json()
    assert resumed["agentEnabled"] and resumed["lease"]["id"] != lease
    # An idempotent enable must not cancel the new worker.
    assert client.put(switch, json={"enabled": True}).is_success
    assert client.get(agent).json()["lease"] == resumed["lease"]


def test_agent_switch_requires_operator(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, scene)
    url = scene + "/agent/enabled"
    token = str(uuid4())
    monkeypatch.setattr(get_settings(), "api_write_token", token)
    auth = {"Authorization": "Bearer " + token}
    assert client.get(url).status_code == 401
    assert client.put(url, json={"enabled": False}).status_code == 401
    assert client.get(url, headers=auth).json()["enabled"] is True
    assert client.put(url, json={"enabled": "false"}, headers=auth).status_code == 422
    assert client.put(url, json={"enabled": False}, headers=auth).is_success


def test_office_paired_gate_and_evidence(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    """Use the Office aggregate scores with synthetic per-camera variation."""
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Office"}).json()["id"]
    agent_on(client, scene)
    pose = [0, 0, 0, 0, 0, 0, 1]
    bounds = [-1] * 3 + [1] * 3
    held = ["kf:a", "kf:b", "kf:c", "kf:d"]
    for ref in ["kf:train", *held]:
        frame = {
            "id": ref,
            "class": "keyframe",
            "layer": "photo",
            "pose": pose,
            "bounds": bounds,
            "provenance": "observed",
            "evidenceRefs": [],
        }
        assert client.post(scene + "/versions", json=dict(op="upsert", element=frame)).is_success
    # Only the scoped worker credential from here through publication and readback.
    token = uuid4().hex
    monkeypatch.setattr(get_settings(), "agent_write_token", token)
    monkeypatch.setattr(get_settings(), "api_write_token", uuid4().hex)
    client.headers.update({"Authorization": "Bearer " + token})
    claim = dict(region="room", fingerprint="one", scan=None)
    lease = client.post(scene + "/agent/claim", json=claim).json()["lease"]["id"]
    reserve = dict(lease=lease, action="reserve", reserveCents=1)
    assert client.post(scene + "/agent/steps", json=reserve).is_success
    part = dict(pose=pose, size=[1, 1, 1], color=0)
    wall = dict(key="wall", name="Wall", stage="shell", bounds=bounds, parts=[part])
    before = dict(psnr=15.45, lpips=0.46623, depthMm=266)
    score = dict(psnr=15.52, lpips=0.46646, depthMm=251)
    samples = [
        dict(ref=ref, before=before, repeat=before, score=dict(score, lpips=score["lpips"] + d))
        for ref, d in zip(held, [-0.001, 0.001] * 2, strict=True)
    ]
    draft = dict(
        lease=lease,
        parent=0,
        author="opus",
        reviewer="astra",
        approved=True,
        evidence=["kf:train"],
        held=held,
        before=before,
        score=score,
        objects=[wall],
        samples=samples,
        source="test",
    )
    url = scene + "/agent/versions"
    # The same aggregate loss with no paired variation is a real regression.
    flat = [dict(row, score=score) for row in samples]
    assert client.post(url, json=dict(draft, samples=flat)).status_code == 409
    assert client.post(url, json=dict(draft, samples=flat, noise={"lpips": 1})).status_code == 422
    assert client.post(url, json=dict(draft, comparison={})).status_code == 422
    # A 1 mm mean gain with a paired SE of sqrt(3) mm cannot win by itself.
    uncertain = [
        dict(row, score=dict(before, depthMm=depth))
        for row, depth in zip(samples, [262, 268, 262, 268], strict=True)
    ]
    assert (
        client.post(
            url, json=dict(draft, score=dict(before, depthMm=265), samples=uncertain)
        ).status_code
        == 409
    )
    # The repeat floor also applies on the first comparison against the photo mesh.
    drift = [dict(row, repeat=score) for row in samples]
    assert client.post(url, json=dict(draft, samples=drift)).status_code == 409
    assert client.post(url, json=dict(draft, samples=samples[:-1])).status_code == 409
    assert client.post(url, json=dict(draft, samples=[samples[0]] * 4)).status_code == 409
    assert client.post(url, json=dict(draft, before=dict(before, psnr=1))).status_code == 409
    assert client.post(url, json=dict(draft, score=dict(score, psnr=99))).status_code == 409
    legacy = {k: v for k, v in draft.items() if k != "samples"}
    assert client.post(url, json=legacy).status_code == 422
    result = client.post(url, json=draft)
    assert result.is_success, result.text
    comparison = result.json()["version"]["comparison"]
    assert comparison["lpips"]["verdict"] == "within"
    assert comparison["lpips"]["repeatSpread"] == 0
    assert math.isclose(comparison["lpips"]["noise"], 0.001 / math.sqrt(3))
    assert comparison["lpips"]["gainThreshold"] == 2 * comparison["lpips"]["noise"]
    assert comparison["depthMm"]["verdict"] == comparison["psnr"]["verdict"] == "gain"
    assert client.get(scene + "/agent").json()["versions"][0]["comparison"] == comparison
    stored = client.get(url + "/1").json()
    assert stored["samples"] == samples and stored["comparison"] == comparison
