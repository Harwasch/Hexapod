"""All non-read operations in the shared-place and key gates, under both settings."""

import re
from datetime import timedelta
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.api import gate
from app.api.v1 import mcp
from app.models import CaptureFile, Job
from app.models.account import AuditEvent
from app.models.agent_run import AgentRun
from app.models.base import utcnow
from app.models.enums import RunStatus, UploadStatus
from app.models.scene import SceneScan, Sensor
from app.services import live_wake, place_keys, worker_wake
from app.services.model_judge import get_judge
from app.storage import S3Storage, get_storage
from tests.modeling_fixtures import FakeJudge, box, frames
from tests.test_draw import CAL
from tests.test_ops_pinned import share
from tests.test_ops_rls import protected as protected
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile
from tests.test_organizations import api as api
from tests.test_scan_lockdown import bearer
from tests.test_scan_lockdown import buckets as buckets
from tests.test_scan_mesh import mesh_place
from tests.test_team_exit import state

PLACE = V + "/places/{scene_id}"
SCENE = V + "/scenes/{scene_id}"
SCAN = SCENE + "/scans/{scan_id}"
CAM = PLACE + "/browser-camera"
ROOM = SCENE + "/token"
RUN = V + "/agent/run"
EDITOR = "share"
CASES = {
    EDITOR: {
        ("PATCH", PLACE),
        ("PATCH", SCENE),
        ("POST", ROOM),
        ("POST", SCENE + "/build"),
        ("POST", SCAN + "/improve"),
        ("POST", PLACE + "/scenes/{group}/pose"),
        ("POST", PLACE + "/placements/{batch}/undo"),
        ("PUT", SCENE + "/sensors/{sensor_id}/calibration"),
        *(
            (method, root + "/scans/{scan_id}" + tail)
            for root in (SCENE, PLACE)
            for method, tail in [("DELETE", ""), ("POST", "/restore")]
        ),
    },
    "place:view": {("POST", ROOM)},
    "sensor:publish": {("POST", ROOM), ("POST", CAM), ("POST", CAM + "/{sensor_id}/recordings")},
    "camera:link": {("POST", CAM + "/link")},
    "place:read": {("POST", place_keys.MCP), ("DELETE", place_keys.MCP)},
    "model:propose": {("POST", place_keys.MCP), ("DELETE", place_keys.MCP)},
    "run": {("POST", RUN + "/save"), ("POST", RUN + "/beat")},
}


def comparable(value: Any, field: str = "") -> object:
    """Compare response contents across fresh fixtures, omitting generated material."""
    if isinstance(value, dict):
        return {key: comparable(item, key) for key, item in value.items()}
    if isinstance(value, list):
        return [comparable(item) for item in value]
    if not isinstance(value, str):
        return value
    if field in {"url", "token", "qrSvg", "code"}:
        assert value
        return field
    if re.match(r"^\d{4}-\d\d-\d\dT", value):
        return "timestamp"
    return re.sub(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "uuid", value)


def test_write_inventory() -> None:
    assert {(tool.scope, tool.name) for tool in mcp.TOOLS.values() if not tool.read_only} == {
        ("model:propose", "propose_model"),
        ("place:read", "log_step"),
    }
    sources = {EDITOR: gate.SHARED_ROUTES.keys(), **place_keys.SCOPES, "run": place_keys._RUN_PATHS}
    assert {
        name: {(method, path) for method, path in entries if method != "GET"}
        for name, entries in sources.items()
    } == CASES


@pytest.mark.parametrize("kind", CASES)
def test_write(
    api: TestClient,
    db: Session,
    protected: None,
    kind: str,
    buckets: list[S3Storage],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = state(api).settings
    settings.livekit_api_key = uuid4().hex
    settings.livekit_api_secret = uuid4().hex
    settings.livekit_url = "wss://example.com"
    settings.browser_camera = "on"
    settings.agent_customers = "on"
    monkeypatch.setattr(worker_wake, "schedule", Mock())
    monkeypatch.setattr(live_wake.WAKER, "nudge", Mock())
    api.app.dependency_overrides[get_storage] = lambda: buckets[0]  # type: ignore[attr-defined]
    api.app.dependency_overrides[get_judge] = FakeJudge  # type: ignore[attr-defined]
    owner = login(api, "owner")
    org = UUID(profile(api, owner)["organization"]["id"])
    editor = login(api, "editor")

    def walk(enabled: bool) -> list[tuple[str, str, int, object]]:
        settings.tenant_rls = enabled
        head, scan, capture = mesh_place(db)
        if kind == "model:propose":
            head.agent_enabled = True
            db.commit()
            dummy = uuid4().hex
            settings.api_write_token = dummy
            frames(TestClient(api.app, headers=bearer(dummy)), f"{V}/scenes/{head.id}")
            db.refresh(head)
        head.owner_id = capture.owner_id = org
        head.agent_enabled = True
        scan.result = "confirmed"
        capture.slug = f"hex-{scan.id}"
        capture.metadata_ = {"bundleFormat": "hex-capture-v1"}
        capture.files = [
            CaptureFile(
                filename="capture.hexcap",
                content_type="application/x-hex-capture",
                storage_key=f"captures/{capture.id}/capture.hexcap",
                status=UploadStatus.COMPLETE,
            )
        ]
        db.commit()
        ids = dict(scene_id=str(head.id), scan_id=str(scan.id), sensor_id=str(scan.sensor_id))
        if kind == EDITOR:
            share(api, head.id, owner, "editor")
            auth = editor
        else:
            db.info["audit"] = {"actor_kind": "system"}
            row, raw = place_keys.issue(
                db,
                owner_id=org,
                scene_id=head.id,
                label="Test",
                scopes=["place:read" if kind == "run" else kind],
            )
            if kind == "run":
                db.add(
                    AgentRun(
                        scene_id=head.id,
                        owner_id=org,
                        route="computer",
                        status="running",
                        cap_microusd=0,
                        key_id=row.id,
                    )
                )
            db.commit()
            auth = bearer(raw)
        results: list[tuple[str, str, int, object]] = []
        refusals: list[tuple[str, str, int, object]] = []

        for path in [
            SCAN + "/events",
            SCAN + "/upload-progress",
            V + "/captures/" + str(capture.id) + "/files",
            SCENE + "/versions",
        ]:
            denied = api.post(path.format(**ids), headers=auth, json={})
            assert denied.status_code in (403, 404)
            refusals.append(
                (
                    "POST",
                    path.replace(str(capture.id), "{capture_id}"),
                    denied.status_code,
                    comparable(denied.json()),
                )
            )

        def call(
            method: str,
            path: str,
            body: dict[str, Any] | None = None,
            status: int = 200,
            **params: int,
        ) -> dict[str, Any]:
            r = api.request(method, path.format(**ids), json=body, headers=auth, params=params)
            assert r.status_code == status, (kind, path, enabled, r.status_code)
            data = r.json() if r.content and status != 405 else {}
            results.append((method, path, status, comparable(data)))
            return dict(data)

        if kind == EDITOR:
            for path in [SCENE, PLACE]:
                improving = path == SCENE
                assert (
                    call("PATCH", path, {"keepImproving": improving})["keepImproving"] is improving
                )
            call("POST", ROOM, {"role": "viewer"})
            second = Sensor(
                id=uuid4(), scene_id=head.id, kind="phone", name="Next", simulated=False
            )
            db.add(second)
            db.flush()
            extra = SceneScan(
                id=uuid4(),
                scene_id=head.id,
                sensor_id=second.id,
                started_at=utcnow() - timedelta(minutes=1),
                stopped_at=utcnow(),
                result="unregistered",
                placement="approximate",
            )
            db.add(extra)
            db.commit()
            ids["group"] = str(extra.id)
            pose = dict(mode="set", x=2, y=0, z=-9, yawDeg=90, uncertaintyM=0.5, uncertaintyDeg=5)
            ids["batch"] = call("POST", PLACE + "/scenes/{group}/pose", pose)["batch"]
            call("POST", PLACE + "/placements/{batch}/undo")
            camera = SCENE + "/sensors/{sensor_id}/calibration"
            call("PUT", camera, CAL, expectedVersion=0)
            retry = dict(CAL, method="T2/retry", registration="lost")
            assert call("PUT", camera, retry, expectedVersion=1)["method"] == "T2/retry"
            assert db.scalar(
                select(AuditEvent.id).where(
                    AuditEvent.target_id == scan.sensor_id, AuditEvent.action == "camera.released"
                )
            )
            for base in (SCENE, PLACE):
                url = base + "/scans/{scan_id}"
                call("DELETE", url, status=204)
                call("POST", url + "/restore")
            call("POST", SCENE + "/build", {"scanId": ids["scan_id"]})
            db.refresh(scan)
            job = db.get(Job, scan.build_job_id)
            assert job
            job.status = RunStatus.COMPLETE
            db.commit()
            improved = call("POST", SCAN + "/improve", {"option": "detail"}, 202)
            db.refresh(scan)
            assert improved["jobId"] == str(scan.improve_job_id)
        elif kind == "place:view":
            call("POST", ROOM, {"role": "viewer"})
        elif kind == "sensor:publish":
            ids["sensor_id"] = call("POST", CAM, {"device": uuid4().hex}, 201)["sensorId"]
            call("POST", ROOM, {"role": "sensor", "sensorId": ids["sensor_id"]})
            recording = call(
                "POST",
                CAM + "/{sensor_id}/recordings",
                {"startedAt": utcnow().isoformat(), "durationS": 5},
                201,
            )
            upload = V + "/captures/" + recording["captureId"] + "/files"
            file = {"filename": "recording.mp4", "contentType": "video/mp4", "bytes": 10}
            assert api.post(upload, headers=auth, json=file).status_code == 403
            assert (
                api.post(upload, headers=bearer(recording["token"]), json=file).status_code == 201
            )
        elif kind == "camera:link":
            other = place(db, org)
            assert (
                api.post(f"{V}/places/{other.id}/browser-camera/link", headers=auth).status_code
                == 403
            )
            assert call("POST", CAM + "/link", status=201)["code"]
        elif kind == "run":
            call("POST", RUN + "/save", {"sizeBytes": 4})
            assert not call("POST", RUN + "/beat", {"state": "running"})["stop"]
            assert call("POST", RUN + "/beat", {"state": "done"})["stop"]
            db.refresh(row)
            assert row.revoked_at
            assert db.scalar(
                select(AuditEvent.id).where(
                    AuditEvent.action == "key.revoked", AuditEvent.target_id == row.id
                )
            )
        else:
            call("DELETE", place_keys.MCP, status=405)
            args: dict[str, Any] = {"note": "Sample note"}
            tool = "log_step"
            if kind == "model:propose":
                tool = "propose_model"
                args = {"objects": [box("lamp")]}
            answer = call(
                "POST",
                place_keys.MCP,
                dict(
                    jsonrpc="2.0", id=1, method="tools/call", params=dict(name=tool, arguments=args)
                ),
            )
            assert not answer["result"]["isError"]
            if kind == "model:propose":
                assert answer["result"]["structuredContent"]["committed"]
            else:
                assert answer["result"]["structuredContent"]["logged"]
        assert {(m, p) for m, p, _, _ in results} == CASES[kind]
        return results + refusals

    assert walk(False) == walk(True)


def test_link_recheck(api: TestClient, db: Session, protected: None) -> None:
    from sqlalchemy.exc import OperationalError

    from app.models.account import Account, Membership, Person, PlaceKey
    from app.models.scene import Scene
    from app.services.errors import ForbiddenError, InvalidInputError
    from app.services.tenant_scope import protect

    me = profile(api, login(api, "camera"))
    person = UUID(me["id"])
    org = UUID(me["organization"]["id"])
    another = profile(api, login(api, "another"))
    other = UUID(another["organization"]["id"])
    db.add_all(
        [
            Membership(account_id=other, person_id=person, role="editor"),
            Membership(account_id=org, person_id=UUID(another["id"]), role="admin"),
        ]
    )
    head = place(db, org)
    sibling = place(db, org)
    db.info["audit"] = {"actor_kind": "person", "actor_id": person}
    parent, _ = place_keys.issue(
        db, owner_id=org, scene_id=head.id, label="Camera", scopes=["camera:link"]
    )
    db.commit()
    account = db.get_one(Account, org)
    member = db.get_one(Membership, (org, person))
    issuer = db.get_one(Person, person)

    def issue(owner: UUID = org, scene: UUID = head.id) -> UUID:
        request = Mock(method="POST", scope={"route": Mock(path_format=CAM + "/link")})
        request.state.caller = gate.Caller(
            "place-key",
            owner,
            place_key=place_keys.PlaceGrant(parent.id, owner, scene, ("camera:link",), person),
        )
        with Session(db.get_bind()) as scoped:
            protect(request, scoped)
            scoped.info["audit"] = {"actor_id": parent.id, "actor_kind": "key"}
            assert scoped.info["tenant_scope"] == (owner, scene)
            assert scoped.get(Account, owner) is None
            assert scoped.get(PlaceKey, parent.id) is None
            key, _, _ = place_keys.pinned_camera(scoped)
            for table, id_ in [(Scene, head.id), (Account, org), (PlaceKey, parent.id)]:
                with Session(db.get_bind()) as writer, pytest.raises(OperationalError) as blocked:
                    writer.get_one(table, id_, with_for_update={"nowait": True, "key_share": True})
                assert getattr(blocked.value.orig, "sqlstate", None) == "55P03"
            scoped.commit()
            return key

    with pytest.raises(ForbiddenError), Session(db.get_bind()) as stranger:
        from app.services.tenant_scope import bind

        bind(stranger, org, head.id)
        place_keys.pinned_camera(stranger)
    child = db.get_one(PlaceKey, issue())
    assert child.issued_by == person and not child.service_issued
    assert child.owner_id == org and child.scene_id == head.id
    assert child.expires_at - child.created_at == timedelta(hours=2)
    assert child.scopes == ["place:view", "sensor:publish"]
    assert db.scalar(
        select(AuditEvent.id).where(
            AuditEvent.target_id == child.id, AuditEvent.action == "key.issued"
        )
    )
    for owner, scene in [(other, head.id), (org, sibling.id)]:
        with pytest.raises(ForbiddenError):
            issue(owner, scene)
    # A home with another member cannot close.
    db.delete(db.get_one(Membership, (org, UUID(another["id"]))))
    db.commit()
    # Changes between authorization and the locked issuance.
    for row, field, value in [
        (head, "deleted_at", utcnow()),
        (head, "owner_id", other),
        (parent, "owner_id", other),
        (parent, "revoked_at", utcnow()),
        (parent, "expires_at", utcnow()),
        (parent, "scopes", ["place:view"]),
        (account, "deleted_at", utcnow()),
        (account, "suspended_at", utcnow()),
        (account, "settings", {"linksAllowed": False}),
        (member, "role", "viewer"),
        (issuer, "deleted_at", utcnow()),
    ]:
        before = getattr(row, field)
        setattr(row, field, value)
        db.commit()
        with pytest.raises(ForbiddenError):
            issue()
        setattr(row, field, before)
        db.commit()
    head.version = 1
    parent.issued_by = None
    db.commit()
    with pytest.raises(ForbiddenError):
        issue()
    parent.service_issued = True
    db.commit()
    camera = db.get_one(PlaceKey, issue())
    assert camera.service_issued and camera.scopes == ["sensor:publish"]
    for _ in range(place_keys.MAX_LIVE_PER_PLACE - 3):
        place_keys.issue(db, owner_id=org, scene_id=head.id, label="Full", scopes=["place:read"])
    db.commit()
    with pytest.raises(InvalidInputError):
        issue()


def test_key_pin(api: TestClient, db: Session, protected: None) -> None:

    from app.models.account import PlaceKey
    from app.services.tenant_scope import protect

    org = UUID(profile(api, login(api, "owner"))["organization"]["id"])
    other = UUID(profile(api, login(api, "other"))["organization"]["id"])
    head = place(db, org)
    sibling = place(db, org)
    db.info["audit"] = {"actor_kind": "system"}
    keys = [
        place_keys.issue(db, owner_id=org, scene_id=head.id, label="Run", scopes=["place:read"])[0]
        for _ in range(2)
    ]
    db.commit()
    for owner, scene, path, allowed in [
        (other, head.id, RUN + "/beat", False),
        (org, sibling.id, RUN + "/beat", False),
        (org, head.id, ROOM, False),
        (org, head.id, RUN + "/beat", True),
    ]:
        request = Mock(method="POST", scope={"route": Mock(path_format=path)})
        request.state.caller = gate.Caller(
            "place-key",
            owner,
            place_key=place_keys.PlaceGrant(keys[0].id, owner, scene, ("place:read",)),
        )
        with Session(db.get_bind()) as scoped:
            protect(request, scoped)
            assert not scoped.scalar(select(PlaceKey.id))
            check = text("select public.teloverse_run_key(:key,:retire)")
            for i, key in enumerate(keys):
                assert scoped.scalar(check, dict(key=key.id, retire=False)) is (allowed and i == 0)
            # A proposal checks the key before locking the scene. No reverse lock order.
            if allowed:
                with Session(db.get_bind()) as writer:
                    writer.get_one(PlaceKey, keys[0].id, with_for_update={"nowait": True})
            scoped.commit()
            if allowed:
                before = keys[0].expires_at
                keys[0].expires_at = utcnow()
                db.commit()
                assert not scoped.scalar(check, dict(key=keys[0].id, retire=False))
                assert not scoped.scalar(check, dict(key=keys[0].id, retire=True))
                keys[0].expires_at = before
                db.commit()
                assert place_keys.revoke(scoped, scene_id=sibling.id, key_id=keys[0].id) == 0
            assert not scoped.scalar(check, dict(key=keys[1].id, retire=True))
            assert scoped.scalar(check, dict(key=keys[0].id, retire=True)) is allowed
            assert not scoped.scalar(check, dict(key=keys[0].id, retire=False))
            assert not scoped.scalar(check, dict(key=keys[0].id, retire=True))
            scoped.commit()
    db.expire_all()
    assert keys[0].revoked_at and keys[1].revoked_at is None


def test_local_keys(engine: Engine, protected: None) -> None:
    from app.db import make_engine
    from app.services.tenant_scope import protect

    pool = make_engine(engine.url, pool_size=1, max_overflow=0)
    try:
        for path, name in [
            (RUN + "/beat", "teloverse.run_key"),
            (CAM + "/link", "teloverse.camera"),
        ]:
            grant = place_keys.PlaceGrant(uuid4(), uuid4(), uuid4(), ())
            request = Mock(method="POST", scope={"route": Mock(path_format=path)})
            request.state.caller = gate.Caller("place-key", grant.owner_id, place_key=grant)
            query = text("SELECT current_setting(:name,true)")
            with Session(pool) as scoped:
                protect(request, scoped)
                assert scoped.scalar(query, dict(name=name)) == str(grant.key_id)
                scoped.commit()
            with pool.connect() as worker:
                assert not worker.scalar(query, dict(name=name))
    finally:
        pool.dispose()
