"""Two independent sets of hosted identities and their place, capture and catalog data."""

import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from functools import cached_property
from typing import Any
from uuid import UUID, uuid4

import boto3
import jwt
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app import models as m
from app.api.deps import _db
from app.api.v1.scenes import room_sensors, snapshot_reader
from app.config import Settings
from app.main import create_app
from app.models import scene as s
from app.models.account import Account, Person, Staff
from app.models.base import utcnow
from app.schemas.site import SiteCreate
from app.services import customer_auth, recent_signin, sites
from app.services.ratelimit import RateLimits
from app.storage import S3Storage, get_storage
from app.worker import sim_scene
from tests.conftest import WORKER_BUCKET, local_network, site_payload
from tests.test_bundle_segments import DATA, DEPTH, ustar
from tests.test_customer_scanning import BUNDLE, phone
from tests.test_draw import CAL
from tests.test_organizations import Headers, V, issue, login, profile, team
from tests.test_places import IDENTITY
from tests.test_scan_lockdown import _Jwks, bearer
from tests.test_scene_query_counts import keyframe
from tests.test_sim_scenes import FakeConverter
from tests.test_team_exit import join, state

OTP = f"{secrets.randbelow(1_000_000):06d}"


def confirm(settings: Settings, email: str, subject: str, otp: str) -> None:
    assert settings.organizations and email and subject and otp == OTP


def owned_tables() -> set[str]:
    # Segments join by scan id and browser sessions by device digest.
    names = {"accounts", "people", "bundle_segments", "browser_sessions"}
    while True:
        children = {
            t.name
            for t in m.Base.metadata.tables.values()
            if {"account_id", "owner_id", "person_id"} & set(t.c.keys())
            or any(f.column.table.name in names for f in t.foreign_keys)
        }
        if children <= names:
            return names
        names |= children


Rows = set[tuple[str, str]]


def snapshot(conn: Connection) -> Rows:
    return {(name, row) for name, row in conn.execute(SNAPSHOT)}


SNAPSHOT = text(
    " UNION ALL ".join(
        f"""SELECT '{name}', row_to_json(r)::text FROM "{name}" r"""
        for name in sorted(owned_tables())
    )
)


@dataclass(repr=False)
class Team:
    name: str
    members: dict[str, Headers]
    ids: dict[str, str]
    link: Headers
    key: Headers
    invitee: Headers
    recovery: Headers
    former: Headers
    rows: Rows

    @cached_property
    def identifiers(self) -> set[bytes]:
        return {match for _, value in self.rows for match in UUID_TEXT.findall(value.encode())}

    def check(self, content: bytes) -> None:
        assert self.name.encode() not in content
        assert self.ids["storage_key"].encode() not in content
        assert self.identifiers.isdisjoint(UUID_TEXT.findall(content))


UUID_TEXT = re.compile(rb"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


@dataclass(repr=False)
class World:
    conn: Connection
    api: TestClient
    a: Team
    b: Team
    storage: S3Storage
    baseline: Rows
    rooms: list[tuple[UUID, UUID]]


UPLOAD = {"filename": "capture.hexcap", "contentType": "application/x-hex-capture", "bytes": 3}
SEGMENT = {
    "members": [{"path": DEPTH[0], "bytes": len(DATA[DEPTH[0]])}],
    "bytes": len(ustar(DEPTH[:1])),
}


def frame() -> dict[str, object]:
    return {"pose": IDENTITY, "patch": keyframe()}


def seed(api: TestClient, conn: Connection, name: str, sent: list[str]) -> Team:
    before = snapshot(conn)
    state(api).rate_limits = RateLimits()
    owner = phone(team(api, login(api, name)))
    org = UUID(owner["X-Organization"])
    person = UUID(profile(api, owner)["id"])
    members = {"owner": owner}
    for role in ("admin", "editor", "viewer"):
        state(api).rate_limits = RateLimits()
        members[role] = phone(join(api, sent, owner, name + role, role))
        assert profile(api, members[role])["organization"]["role"] == role
    viewer = profile(api, members["viewer"])["id"]
    state(api).rate_limits = RateLimits()
    former = join(api, sent, owner, name + "past", "viewer")
    assert api.post(V + "/organization/leave", headers=former).is_success
    state(api).rate_limits = RateLimits()
    invitee = login(api, name + "next")
    personal_home = profile(api, invitee)["homeOrganizationId"]
    former_home = profile(api, {"Authorization": former["Authorization"]})["homeOrganizationId"]
    invitation = issue(api, owner, name + "next")
    invite_token = sent[-1]

    def post(path: str, **data: Any) -> Any:
        response = api.post(V + path, headers=owner, json=data)
        assert response.is_success, (path, response.status_code, response.text)
        return response.json()

    state(api).rate_limits = RateLimits()
    recovery = login(api, name + "exit")
    exit_person = profile(api, recovery)
    scan = uuid4()
    made = post("/scenes/phone", name=name, scanId=str(scan), keyframes=[frame(), frame()])
    place = UUID(made["sceneId"])
    base = f"/places/{place}"
    link = post(base + "/links")
    shared = api.post(V + "/shares/open", json={"token": link["token"]})
    assert shared.is_success
    key = post(base + "/keys", label=name, scopes=["place:view", "place:read"])
    pairing = post("/places/pairing", name=name + "paired")
    grant = post(base + "/support", reason=name)
    post(base + "/shares", email=name + "reader@example.com", role="viewer")
    video = post("/scan-requests", name=name, email=name + "@example.com", notes=name)
    segment = uuid4()
    started = api.put(
        V + f"/captures/bundles/{scan}/segments/{segment}", headers=owner, json=SEGMENT
    )
    assert started.is_success, started.text
    capture = api.put(V + f"/captures/bundles/{scan}", headers=owner, json=BUNDLE | {"name": name})
    assert capture.is_success, capture.text
    cid = UUID(capture.json()["id"])
    upload = api.put(V + f"/captures/{cid}/bundle-upload", headers=owner, json=UPLOAD)
    assert upload.is_success, upload.text
    ids = dict(
        personal_home=personal_home,
        former_home=former_home,
        segment_id=str(segment),
        scene_id=str(place),
        place_id=str(place),
        scan_id=str(scan),
        capture_id=str(cid),
        bundle_id=str(scan),
        file_id=upload.json()["id"],
        storage_key=upload.json()["storageKey"],
        person_id=viewer,
        invite_id=invitation,
        invite_token=invite_token,
        link_token=link["token"],
        key_id=key["id"],
        share_id=link["id"],
        grant_id=grant["id"],
        code=pairing["code"],
        paired=pairing["placeId"],
        video=video["video"],
        version="1",
        kind="classes",
        key=name,
    )
    with Session(conn, join_transaction_mode="create_savepoint") as db:
        db.get_one(Account, org).name = name
        db.get_one(Person, person).name = name
        visit = db.get_one(s.SceneScan, scan)
        assert visit.sensor_id and visit.device_hash
        ids["sensor_id"] = str(visit.sensor_id)
        db.get_one(s.Sensor, visit.sensor_id).name = name
        assert db.get_one(s.Scene, place).owner_id == org
        pending = s.SceneScan(
            scene_id=UUID(ids["paired"]),
            result="pending",
            seed={"place": str(place)},
            device_hash=visit.device_hash,
        )
        db.add(pending)
        db.flush()
        ids["pending"] = str(pending.id)
        departed = db.get_one(Person, UUID(exit_person["id"]))
        assert departed.legacy_account_id
        departed.deleted_at = utcnow()
        db.get_one(Account, departed.legacy_account_id).deleted_at = departed.deleted_at
        db.add(
            m.AccountErasure(
                account_id=departed.legacy_account_id,
                person_id=departed.id,
                subject=name,
                requested_at=departed.deleted_at,
            )
        )
        catalog(db, org, name, ids)
        history(db, org, person, visit, name, ids)
        publish(db, place, name, ids)
        db.commit()
    converter = FakeConverter()
    factory = sessionmaker(conn, expire_on_commit=False, join_transaction_mode="create_savepoint")
    assert sim_scene.convert_one(factory, convert=converter)
    assert {row["class"] for row in converter.given} == {name, name + "wall"}
    return Team(
        name,
        members,
        ids,
        bearer(shared.json()["bearer"]),
        bearer(key["key"]),
        invitee,
        recovery,
        {"Authorization": former["Authorization"]},
        snapshot(conn) - before,
    )


@pytest.fixture(scope="module")
def world(engine: Engine) -> Iterator[World]:
    settings = Settings(
        _env_file=None,
        organizations=True,
        auth_self_hosted=False,
        data_export=False,
        billing="off",
        staff_login=False,
        sso=False,
        scim=False,
        legal_live=False,
        tenant_rls=False,
        api_warm_start=False,
        api_write_token=secrets.token_hex(),
        customer_auth_base_url="https://example.com",
        customer_auth_issuer="https://example.com",
        livekit_url="ws://localhost",
        livekit_api_secret=secrets.token_hex(),
        livekit_api_key=secrets.token_hex(8),
    )
    sent: list[str] = []

    class Mail:
        def send(self, email: str, secret: str) -> None:
            sent.append(secret)

    with pytest.MonkeyPatch.context() as patch, engine.connect() as conn, mock_aws():
        local_network(patch)
        patch.setattr(recent_signin, "confirm", confirm)
        patch.setattr(customer_auth, "_jwks", lambda url: _Jwks())
        # A loaded machine can need longer than a token's fifteen minutes for one module.
        decode = jwt.decode
        patch.setattr(jwt, "decode", lambda *a, **k: decode(*a, **k | {"leeway": 7200}))
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=WORKER_BUCKET)
        storage = S3Storage(
            bucket=WORKER_BUCKET,
            endpoint_url=None,
            access_key=secrets.token_hex(),
            secret_key=secrets.token_hex(),
            region="us-east-1",
            public_base_url=None,
        )
        conn.execution_options(isolation_level="REPEATABLE READ")
        conn.begin()
        # Previous modules can leave hosted profiles after their accounts are removed.
        conn.execute(text("DELETE FROM people"))

        def session() -> Iterator[Session]:
            with Session(
                conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
            ) as db:
                yield db

        app = create_app(settings)
        app.dependency_overrides[_db] = session
        # The whole fixture already uses repeatable read on this connection.
        app.dependency_overrides[snapshot_reader] = session
        rooms: list[tuple[UUID, UUID]] = []
        app.dependency_overrides[room_sensors] = lambda: rooms
        app.dependency_overrides[get_storage] = lambda: storage
        app.state.invite_sender = Mail()
        with TestClient(app) as api:
            a = seed(api, conn, "northfield", sent)
            b = seed(api, conn, "southfield", sent)
            yield World(conn, api, a, b, storage, snapshot(conn), rooms)


def catalog(db: Session, org: UUID, name: str, ids: dict[str, str]) -> None:
    def add[T](row: T) -> T:
        db.add(row)
        db.flush()
        return row

    now = utcnow()
    site = sites.create_site(
        db,
        SiteCreate.model_validate(site_payload(name=name, description=name)),
        commit=False,
        owner=org,
    )
    site.assets[0].name = name
    site.bookmarks[0].name = name
    ids["site_id"] = str(site.id)
    position = dict(site_id=site.id, lat=0, lon=0, height=0, height_datum="ellipsoid-wgs84")
    db.add(m.SiteFrame(**position, epsg=32631, source="registration"))
    db.add(
        m.SiteCheckTarget(
            **position, role="check", label=name, source=name, sigma_h_m=1, sigma_v_m=1
        )
    )
    capture = add(
        m.Capture(owner_id=org, site_id=site.id, name=name, slug=name, kind=m.CaptureKind.VIDEO)
    )
    db.add(
        m.CaptureFile(
            capture_id=capture.id,
            filename=name,
            storage_key=f"captures/{capture.id}/source/{name}",
            status=m.UploadStatus.COMPLETE,
        )
    )
    job = add(m.Job(capture_id=capture.id, recipe=name, recipe_version="1"))
    ids.update(job_id=str(job.id), job_capture=str(capture.id))
    finished = add(
        m.Job(
            capture_id=capture.id,
            recipe="model-reconstruct",
            recipe_version="1",
            status=m.RunStatus.COMPLETE,
            finished_at=now,
        )
    )
    step = add(m.JobStep(job_id=finished.id, ordinal=1, stage_id=name, impl=name))
    db.add(
        m.Artifact(
            job_step_id=step.id,
            kind=m.ArtifactKind.MESH,
            storage_key=f"captures/{capture.id}/model.glb",
        )
    )
    db.add(
        m.Artifact(
            job_step_id=step.id,
            kind=m.ArtifactKind.SPLAT,
            storage_key=f"captures/{capture.id}/canonical.ply",
        )
    )
    db.add(
        s.PhotoPose(
            job_id=job.id,
            capture_id=capture.id,
            frame_us=1,
            frame_index=1,
            first=True,
            status="placed",
            pose=IDENTITY,
        )
    )
    epoch = add(
        m.Epoch(
            site_id=site.id,
            capture_id=capture.id,
            job_id=job.id,
            ordinal=1,
            observed_at=now,
            observed_at_source="created",
            footprint=site.boundary,
            platform="phone-video",
            status="published",
            join_method="explicit",
        )
    )
    db.add(
        m.EpochMap(
            epoch_id=epoch.id,
            asset_id=site.assets[0].id,
            job_id=job.id,
            kind="confidence",
            format=name,
            version=1,
            url=name,
            cell_m=1,
            level=1,
            descriptor={},
            summary={},
        )
    )
    add(
        m.AskRun(
            id=name, request_hash=name, capture_id=capture.id, site_id=site.id, state="complete"
        )
    )
    db.add(
        m.ScanEntity(
            capture_id=capture.id,
            site_id=site.id,
            ask_id=name,
            world_anchor="POINT Z (0 0 1)",
            entity={"name": name},
        )
    )
    workspace = add(m.Workspace(name=name))
    land = add(m.LandArea(workspace_id=workspace.id, name=name, boundary=site.boundary, source={}))
    add(m.LandBoundaryRevision(land_id=land.id, revision=1, boundary={}, source={}, note=name))
    action = add(m.LandAction(land_id=land.id, created_by=name))
    plan = add(
        m.Plan(
            site_id=site.id,
            workspace_id=workspace.id,
            land_id=land.id,
            project_id=name,
            title=name,
            objective=name,
            goal=name,
            start_date=now.date(),
        )
    )
    db.add(m.PlanRevision(plan_id=plan.id, revision=1, note=name))
    db.add(
        m.LandActionRevision(
            action_id=action.id,
            land_id=land.id,
            boundary_revision=1,
            revision=1,
            payload={},
            effective_boundary={},
            note=name,
            mission_id=plan.id,
        )
    )


def history(
    db: Session, org: UUID, person: UUID, visit: s.SceneScan, name: str, ids: dict[str, str]
) -> None:
    now = utcnow()
    later = now + timedelta(days=1)
    scene = visit.scene_id
    sensor = visit.sensor_id
    assert sensor and visit.device_hash
    browser = s.Sensor(scene_id=scene, kind="browser", name=name + "camera", simulated=False)
    second = s.SceneScan(scene_id=scene, stopped_at=now, placement="approximate")
    alert = s.SceneAlert(scene_id=scene, text=name)
    db.add_all([browser, second, alert])
    db.flush()
    second.sensor_id = browser.id
    second.scene_group = second.id
    batch = uuid4()
    ids.update(
        group=str(second.id), batch=str(batch), alert_id=str(alert.id), browser=str(browser.id)
    )
    placement = dict(
        pose=IDENTITY,
        group=str(second.id),
        placement="approximate",
        uncertaintyM=None,
        uncertaintyDeg=None,
    )
    db.add_all(
        [
            s.PlaceLink(
                scene_id=scene,
                a_scan_id=visit.id,
                b_scan_id=second.id,
                kind="start",
                transform=IDENTITY,
                sigma_m=1,
                sigma_deg=1,
            ),
            s.ScenePlacement(
                scene_id=scene,
                batch_id=batch,
                scan_id=second.id,
                reason="hand",
                before=placement,
                after=placement,
            ),
            s.SceneNudge(
                scene_id=scene,
                batch_id=batch,
                scene_group=second.id,
                anchor_scan_id=second.id,
                pose=IDENTITY,
                sigma_m=1,
                sigma_deg=1,
            ),
            s.SensorPresence(sensor_id=sensor, started_at=visit.started_at, ended_at=now),
            s.AlertChecks(scene_id=scene, day=now.date(), checks=1),
            s.Calibration(sensor_id=sensor, version=1, data=CAL),
            s.PlacementAttempts(sensor_id=sensor, attempts=[]),
            s.SceneEvent(
                scene_id=scene,
                sensor_id=sensor,
                time=now,
                kind="observed",
                element_refs=[],
                payload={"name": name},
                version=1,
            ),
            s.PhonePlace(scene_id=UUID(ids["paired"]), device_hash=visit.device_hash, paired=True),
            s.BrowserSession(
                label=name,
                device_hash=visit.device_hash,
                token_hash=secrets.token_hex(),
                issued_at=now,
                expires_at=later,
            ),
            s.TapoBridge(scene_id=scene, token_hash=secrets.token_hex()),
            m.Capture(
                owner_id=org,
                slug=name + "recording",
                name=name + "recording",
                sensor="browser",
                kind=m.CaptureKind.VIDEO,
                captured_at=now,
                metadata_={
                    "origin": "browser-camera",
                    "sceneId": str(scene),
                    "sensorId": str(browser.id),
                    "durationS": 5,
                },
            ),
            m.SimScene(scene_id=scene, requested_at=now),
            m.LibraryEntry(
                scene_id=scene,
                kind="classes",
                version=1,
                key=name,
                data=dict(
                    name=name,
                    primitive="box",
                    version=1,
                    minSize=[0.3] * 3,
                    maxSize=[2] * 3,
                    articulation=[],
                    physics={"massKg": 8},
                ),
            ),
            m.AccessLog(
                owner_id=org,
                scene_id=scene,
                credential="support",
                method="GET",
                path=f"/scenes/{scene}",
            ),
            m.DeletionReceipt(
                owner_id=org,
                subject="place",
                subject_id=uuid4(),
                requested_at=now,
                backups_clear_at=later,
            ),
            m.SigninPolicy(account_id=org),
            m.SigninRemoved(account_id=org, person_id=uuid4()),
            m.DataExport(account_id=org, person_id=person),
            m.AgentCredit(owner_id=org, source="grant", reference=name),
            m.AgentConsent(
                scene_id=scene, enabled=False, actor_kind="customer", source="web", actor_id=org
            ),
            m.AgentStep(scene_id=scene, action="done", note=name),
        ]
    )
    db.get_one(s.Sensor, sensor).calibration_version = 1
    former = Person(principal_id=secrets.token_hex(), name=name + "former", deleted_at=now)
    consent = m.Consent(person_id=person, document="recording", version=name, surface="web")
    run = m.AgentRun(scene_id=scene, owner_id=org, route="ours", cap_microusd=1)
    draw = m.DrawView(
        scene_id=scene,
        idempotency_key=uuid4(),
        request={},
        camera={},
        created_at=now,
        deadline=later,
        reserved_micros=1,
        skipped=[],
    )
    db.add_all([former, consent, run, draw])
    db.flush()
    ids.update(run_id=str(run.id), draw_id=str(draw.id))
    db.add_all(
        [
            m.SigninLink(
                principal_id=former.principal_id, person_id=former.id, subject=name, hosted=True
            ),
            Staff(person_id=former.id, role="support"),
            m.AgentPermission(scene_id=scene, purpose="modeling", consent_id=consent.id),
            m.RunPermission(run_id=run.id, consent_id=consent.id),
            m.AgentCharge(
                scene_id=scene, run_id=run.id, kind="machine", provider=name, reserved_microusd=1
            ),
        ]
    )


def publish(db: Session, scene: UUID, name: str, ids: dict[str, str]) -> None:
    import base64

    from app.api.v1 import modeling, scenes
    from app.schemas import modeling as model
    from app.schemas.scene import RevisionCreate
    from tests.modeling_fixtures import box
    from tests.test_place_lod import grid_packet

    head = db.get_one(s.Scene, scene)
    sensor = ids["sensor_id"]
    chunk = RevisionCreate.model_validate(
        dict(
            op="upsert",
            expectedVersion=0,
            previewBase64=base64.b64encode(grid_packet(1, 4, 0)).decode(),
            element={
                "id": f"mesh:{sensor}:1",
                "class": "chunk",
                "layer": "mesh",
                "pose": IDENTITY,
                "bounds": [0, 0, 0, 1, 1, 1],
                "provenance": "observed",
                "evidenceRefs": [sensor],
            },
        )
    )
    ids["chunk"] = str(scenes.append(db, head, chunk, utcnow()).version)
    ids["level"] = "0"
    db.flush()
    metrics = dict(psnr=10, lpips=0.5, depthMm=20)
    for parent in (0, 1):
        draft = model.StoredModel.model_validate(
            dict(
                parent=parent,
                author="owner",
                reviewer=None,
                approved=False,
                evidence=[f"kf:{sensor}:start0"],
                held=[f"kf:{sensor}:start1"],
                source=name,
                score=metrics,
                before=metrics,
                objects=[
                    box(name, 17 + parent),
                    dict(box(name + "wall"), stage="shell", meshBase64=None),
                ],
            )
        )
        modeling.publish(db, head, modeling.status(db, head), draft, name, provenance="edited")
