from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models.scene import Scene
from app.services import place_pairing
from tests import test_organization_rules, test_shared_history
from tests.test_ops_rls import protected as protected
from tests.test_organizations import V, login
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_team_exit import state


@pytest.fixture
def scoped(api: TestClient, protected: None) -> TestClient:
    settings = state(api).settings
    settings.tenant_rls = True
    settings.guest_scans = True
    settings.livekit_api_key = uuid4().hex
    settings.livekit_api_secret = uuid4().hex
    settings.livekit_url = "wss://example.com"
    return api


def test_start(scoped: TestClient) -> None:
    a = login(scoped, "one")
    body = {"scanId": str(uuid4()), "name": "Room"}
    for _ in range(2):
        assert scoped.post(V + "/places/phone", headers=a, json=body).status_code == 201


def test_sequence_grants(engine: Engine, protected: None) -> None:
    from app.scripts.tenant_security import POLICIES

    with engine.connect() as c:
        sequences = list(
            c.scalars(
                text("""
          SELECT pg_get_serial_sequence(format('public.%I',table_name),column_name)
          FROM information_schema.columns
          WHERE table_schema='public' AND table_name=ANY(:names)
          AND (is_identity='YES' OR column_default LIKE 'nextval%')
        """),
                dict(names=list(POLICIES)),
            )
        )
        assert len(sequences) >= 3
        for seq in sequences:
            assert c.scalar(
                text("SELECT has_sequence_privilege('teloverse_tenant',:s,'USAGE')"), dict(s=seq)
            ), seq


@pytest.mark.parametrize("via_key", [True, False])
def test_record(scoped: TestClient, db: Session, via_key: bool) -> None:
    test_organization_rules.test_browser_build_budget(scoped, db, via_key)


def test_guest(scoped: TestClient, db: Session, sent: list[str]) -> None:
    test_organization_rules.test_claimed_key_and_recording(scoped, db, sent)


def test_redeem(scoped: TestClient, db: Session) -> None:
    a = login(scoped, "one")
    b = login(scoped, "two")
    guest = scoped.post(V + "/guest-scans").json()
    place = db.get_one(Scene, UUID(guest["placeId"]))
    code, _ = place_pairing.issue(db, place)
    db.commit()
    url = V + "/places/pairing/redeem"
    a["X-Hex-Phone-Instance"] = b["X-Hex-Phone-Instance"] = uuid4().hex
    assert scoped.post(url, headers=a, json={"code": code}).is_success
    assert not scoped.post(url, headers=b, json={"code": code}).is_success


@pytest.mark.parametrize("surface", ["link", "share"])
def test_history(scoped: TestClient, db: Session, sent: list[str], surface: str) -> None:
    test_shared_history.test_shared_history(scoped, db, sent, surface)


def test_scan_owner(scoped: TestClient, db: Session) -> None:
    from app.models.account import GUEST_ACCOUNT_ID
    from app.models.scene import SceneScan

    place = test_organization_rules.place(db, GUEST_ACCOUNT_ID)
    scan = SceneScan(scene_id=place.id)
    db.add(scan)
    db.commit()
    a = login(scoped, "one")
    r = scoped.post(V + "/places/phone", headers=a, json={"scanId": str(scan.id), "name": "Room"})
    assert r.status_code == 404


def test_history_scope(engine: Engine, db: Session, protected: None) -> None:
    from app.models.account import FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID
    from app.models.base import utcnow
    from app.models.scene import Revision, SceneEvent, SceneScan
    from app.services.scene_history import visible_events
    from app.services.tenant_scope import bind

    source = test_organization_rules.place(db, FOUNDER_ACCOUNT_ID)
    target = test_organization_rules.place(db, FOUNDER_ACCOUNT_ID)
    scan = SceneScan(scene_id=target.id, deleted_at=utcnow())
    db.add(scan)
    db.flush()
    old = uuid4()
    event = uuid4()
    db.add(
        Revision(scene_id=source.id, version=1, effective_at=utcnow(), op="event", event_id=event)
    )
    db.add(
        SceneEvent(
            id=event,
            scene_id=source.id,
            version=1,
            time=utcnow(),
            kind="departed",
            element_refs=[],
            payload={"scan": {"id": str(scan.id), "sensorId": str(old)}},
        )
    )
    db.commit()
    for org, pin, expected in [
        (source.owner_id, source.id, [(scan.id, old)]),
        (source.owner_id, target.id, []),
        (GUEST_ACCOUNT_ID, source.id, []),
    ]:
        with Session(engine) as scoped_session:
            bind(scoped_session, org, pin)
            assert (
                scoped_session.execute(text("SELECT * FROM public.teloverse_hidden()"))
                .tuples()
                .all()
                == expected
            )
            rows = visible_events(scoped_session, source.id, None, utcnow())
            if expected:
                assert len(rows) == 1 and rows[0].kind == "departed" and rows[0].payload == {}
            else:
                assert not rows


def test_two_cameras(scoped: TestClient, db: Session) -> None:
    from app.models.base import utcnow
    from app.models.scene import Sensor
    from tests.test_organizations import profile

    state(scoped).settings.browser_camera = "on"
    for name in ("one", "two"):
        h = login(scoped, name)
        head = test_organization_rules.place(db, profile(scoped, h)["organization"]["id"])
        sensor = Sensor(scene_id=head.id, name="Camera", kind="browser", simulated=False)
        db.add(sensor)
        db.commit()
        response = scoped.post(
            V + f"/places/{head.id}/browser-camera/{sensor.id}/recordings",
            headers=h,
            json={"startedAt": utcnow().isoformat(), "durationS": 1},
        )
        assert response.status_code == 201


def test_retire(engine: Engine) -> None:
    from app.scripts.tenant_security import install, uninstall

    # A failed removal must roll back role creation as well as database grants.
    with engine.connect() as c:
        c.execute(text("CREATE ROLE teloverse_tenant NOLOGIN"))
        install(c)
        uninstall(c)
        assert not c.scalar(
            text("""SELECT count(*) FROM pg_class
          WHERE relkind='S' AND relnamespace='public'::regnamespace
            AND CASE WHEN relkind='S' THEN has_sequence_privilege('teloverse_tenant',oid,'USAGE') END""")
        )
        assert not c.scalar(
            text("""SELECT count(*) FROM pg_proc
          WHERE proname IN ('teloverse_hidden','teloverse_total')""")
        )


def test_guest_camera(scoped: TestClient) -> None:
    from tests.test_guest_scans import DEVICE, begin
    from tests.test_scan_lockdown import camera_path

    state(scoped).settings.browser_camera = "on"
    place, who, _ = begin(scoped)
    result = scoped.post(camera_path(place), headers=who, json=DEVICE)
    assert result.status_code == 201
