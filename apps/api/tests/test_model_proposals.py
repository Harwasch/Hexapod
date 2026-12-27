from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.api.place_keys_stub import issue
from app.config import get_settings
from app.schemas import modeling as m
from app.services import place_frames
from app.services.errors import ConflictError
from app.services.model_judge import UnavailableJudge
from app.services.model_proposals import feedback, propose
from app.storage import S3Storage, get_storage
from tests.modeling_fixtures import ROOT, FakeJudge, agent_on, box, frames


def new_place(client: TestClient, storage: S3Storage) -> tuple[str, UUID, dict[str, list[str]]]:
    client.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, scene)
    return scene, UUID(scene.rsplit("/", 1)[1]), frames(client, scene)


def objects(*keys: str) -> list[m.ObjectModel]:
    return [m.ObjectModel.model_validate(box(k)) for k in keys]


def test_proposal_is_judged_then_committed_by_the_ratchet(
    client: TestClient, db: Session, storage: S3Storage
) -> None:
    scene, sid, sides = new_place(client, storage)
    judge = FakeJudge()
    result = propose(db, storage, judge, sid, objects("lamp"), note="first try")
    assert result.committed and result.version == 1 and result.cost_cents == 40
    (request,) = judge.requests
    assert [f.id for f in request.held] == sides["held"]
    assert [f.id for f in request.train] == sides["train"] and request.old == []
    info = client.get(scene + "/agent").json()
    assert info["versions"][0]["author"] == "customer"
    assert info["versions"][0]["reviewer"] == "judge"
    assert info["reservedCents"] == {str(sid): 40}
    stored = client.get(scene + "/agent/versions/1").json()
    assert stored["held"] == sides["held"] and stored["evidence"] == sides["train"]
    assert stored["source"] == "first try" and stored["lease"] is None
    # The owner's compare view: stored renders, no judge call.
    compare = client.get(scene + "/agent/versions/1/compare").json()
    assert len(judge.requests) == 1
    (pair,) = compare["pairs"]
    assert pair["ref"] == sides["held"][0] and pair["score"]["psnr"] == 11
    assert f"scenes/{sid}/agent/judge/{result.judge_run}/0-photo.jpg" in pair["photoUrl"]
    assert compare["comparison"]["psnr"]["verdict"] == "gain"
    # The builder's feedback: regions and coarse error maps under the MCP prefix only.
    seen = feedback(db, storage, sid)
    assert seen["worstRegions"][0]["depthMm"] == 30
    assert all(f"scenes/{sid}/mcp/feedback/" in url for url in seen["overlays"])
    assert "judge" not in str(seen["overlays"])
    # No gain: judged, recorded, not committed, still charged.
    flat = propose(db, storage, FakeJudge(gain=0), sid, objects("lamp", "chair"))
    assert not flat.committed and "No improvement" in (flat.reason or "")
    assert client.get(scene + "/agent").json()["reservedCents"] == {str(sid): 80}
    assert feedback(db, storage, sid)["run"] == str(flat.judge_run)
    assert client.get(scene + "/agent/versions/2").status_code == 404


def test_baseline_includes_owner_edits(client: TestClient, db: Session, storage: S3Storage) -> None:
    scene, sid, _ = new_place(client, storage)
    assert propose(db, storage, FakeJudge(), sid, objects("lamp", "chair")).committed
    edit = {
        "edits": [{"id": "lamp", "pose": [1, 0, 0, 0, 0, 0, 1]}, {"id": "chair", "hidden": True}]
    }
    assert client.post(scene + "/agent/versions/1/edits", json=edit).is_success
    judge = FakeJudge()
    changed = [m.ObjectModel.model_validate(box("lamp", 50)), *objects("chair")]
    later = propose(db, storage, judge, sid, changed)
    assert later.committed and later.version == 3
    old = {o["key"]: o for o in judge.requests[0].old}
    new = {o["key"]: o for o in judge.requests[0].new}
    assert old["lamp"]["offset"] == [1, 0, 0, 0, 0, 0, 1] and old["chair"]["hidden"]
    assert new["lamp"]["offset"] == [1, 0, 0, 0, 0, 0, 1] and new["chair"]["hidden"]
    compare = client.get(scene + "/agent/versions/2/compare").json()
    assert compare["provenance"] == "edited" and compare["pairs"] == []


def refused(code: str, *args: object) -> None:
    with pytest.raises(ConflictError) as caught:
        propose(*args)  # type: ignore[arg-type]
    assert caught.value.code == code, caught.value


def test_proposal_gates(client: TestClient, db: Session, storage: S3Storage) -> None:
    scene, sid, _ = new_place(client, storage)
    lamp = objects("lamp")
    refused("judge_unavailable", db, storage, UnavailableJudge(), sid, lamp)
    assert client.get(scene + "/agent").json()["reservedCents"] == {}
    assert client.put(scene + "/agent/enabled", json={"enabled": False}).is_success
    refused("agent_disabled", db, storage, FakeJudge(), sid, lamp)
    assert client.put(scene + "/agent/enabled", json={"enabled": True}).is_success
    lease = client.post(scene + "/agent/claim", json=dict(region="r", fingerprint="f", scan=None))
    refused("agent_busy", db, storage, FakeJudge(), sid, lamp)
    step = dict(lease=lease.json()["lease"]["id"], action="reserve", reserveCents=440)
    assert client.post(scene + "/agent/steps", json=step).is_success
    assert client.post(scene + "/agent/steps", json=dict(step, action="done")).is_success
    judge = FakeJudge()
    assert propose(db, storage, judge, sid, lamp).cost_cents == 40  # 480 of 500
    refused("budget_exhausted", db, storage, judge, sid, objects("chair"))
    assert len(judge.requests) == 1


def test_proposal_needs_both_sides(client: TestClient, db: Session, storage: S3Storage) -> None:
    client.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    sid = UUID(client.post(ROOT, json={"name": "Empty"}).json()["id"])
    agent_on(client, f"{ROOT}/{sid}")
    refused("no_frames", db, storage, FakeJudge(), sid, objects("lamp"))


def test_held_frames_are_never_linked(client: TestClient, db: Session, storage: S3Storage) -> None:
    _, sid, sides = new_place(client, storage)
    assert [f.id for f in place_frames.training(db, sid)] == sides["train"]
    for ref in [*sides["held"], "kf:nothing", str(uuid4())]:
        with pytest.raises(Exception) as caught:
            place_frames.training_frame(db, sid, ref)
        assert str(caught.value) == f"frame {ref} not found"
    links = place_frames.frame_links(
        db, storage, sid, place_frames.training_frame(db, sid, sides["train"][0])
    )
    assert links["depth"]["width"] == 2 and links["intrinsics"]["pixels"] == [4, 3, 2, 1.5]
    assert all(f"scenes/{sid}/mcp/frames/" in links[k]["url"] for k in ("image", "depth"))
    with pytest.raises(ValueError):
        place_frames.signed(storage, sid, f"scenes/{uuid4()}/mcp/frames/1/image.jpg")
    with pytest.raises(ValueError):
        place_frames.signed(storage, sid, f"scenes/{sid}/mcp/../agent/judge/x.jpg")


def test_compare_is_the_owners_view(
    client: TestClient, db: Session, storage: S3Storage, monkeypatch: MonkeyPatch
) -> None:
    scene, sid, _ = new_place(client, storage)
    assert propose(db, storage, FakeJudge(), sid, objects("lamp")).committed
    key, _ = issue(db, owner_id=uuid4(), scene_id=sid, scopes=["place:read", "model:propose"])
    db.commit()
    owner, agent = uuid4().hex, uuid4().hex
    monkeypatch.setattr(get_settings(), "api_write_token", owner)
    monkeypatch.setattr(get_settings(), "agent_write_token", agent)
    url = scene + "/agent/versions/1/compare"
    assert client.get(url, headers={"Authorization": "Bearer " + agent}).status_code == 403
    assert client.get(url, headers={"Authorization": "Bearer " + key}).status_code == 401
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"Authorization": "Bearer " + owner}).json()["pairs"]
    assert (
        client.get(
            scene + "/agent/versions/7/compare", headers={"Authorization": "Bearer " + owner}
        ).status_code
        == 404
    )


def test_the_runner_splits_previews_as_the_api_does(
    client: TestClient, db: Session, storage: S3Storage
) -> None:
    """The runner's rule (tools/live/agent/held_split.py) on the header each preview
    carries gives exactly the API's held-out frames."""
    import hashlib
    import importlib.util
    from pathlib import Path

    from app.services import held_split

    path = Path(__file__).resolve().parents[3] / "tools/live/agent/held_split.py"
    spec = importlib.util.spec_from_file_location("runner_held_split", path)
    assert spec and spec.loader
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    scene, sid, sides = new_place(client, storage)
    api_held = {f.id for f in place_frames.frames(db, sid) if f.held}
    assert api_held == set(sides["held"])
    rows = [
        e for e in client.get(scene + "/snapshot").json()["elements"] if e["class"] == "keyframe"
    ]
    runner_held = set()
    for row in rows:
        preview = client.get(f"{scene}/previews/{row['version']}")
        header = preview.headers[runner.HEADER]
        assert header == hashlib.sha256(preview.content).hexdigest()  # stored == served here
        if runner.held(bytes.fromhex(header)):
            runner_held.add(row["id"])
    assert runner_held == api_held and runner.HEADER == held_split.HEADER
    small = client.get(f"{scene}/previews/{rows[0]['version']}", params={"max": 64})
    assert held_split.HEADER not in small.headers  # only full previews, the runner's reads
