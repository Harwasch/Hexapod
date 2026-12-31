from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models import Capture
from app.models.account import GUEST_ACCOUNT_ID, Account, InviteDelivery, UsageEvent
from app.models.agent_run import AgentCharge
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.scene import AlertSpend, SceneScan
from app.services import (
    agent_money,
    alert_spend,
    draw,
    guest_scans,
    live_build,
    phone_access,
    usage,
)
from app.services.errors import ConflictError
from app.services.ratelimit import RateLimited
from app.services.tenant_scope import bind
from tests.test_ops_rls import protected as protected
from tests.test_organization_rules import place
from tests.test_organizations import api as api
from tests.test_organizations import login, profile, team
from tests.test_photo_poses import build
from tests.test_request_videos import FORM
from tests.test_scan_requests import URL
from tests.test_team_exit import state


def test_request_total(api: TestClient, protected: None) -> None:
    s = state(api).settings
    s.tenant_rls = True
    s.scan_requests_daily_cap = 1
    for name, expected in (("first", 202), ("second", 503)):
        result = api.post(URL, headers=login(api, name), json=FORM)
        assert result.status_code == expected


@pytest.mark.parametrize(
    "metric",
    [
        "agent",
        "draw",
        "average",
        "phone",
        "room",
        "live",
        "build",
        "signups",
        "teams",
        "owner",
        "sender",
        "address",
        "alerts",
        "guest",
        "places",
    ],
)
def test_total(metric: str, api: TestClient, engine: Engine, db: Session, protected: None) -> None:
    settings = state(api).settings
    settings.draw_daily_cap_cents = 5
    h = login(api, "person")
    person = profile(api, h)
    who = UUID(person["id"])
    one = UUID(person["organization"]["id"])
    two = UUID(team(api, h)["X-Organization"])
    other = UUID(team(api, h)["X-Organization"])
    head = place(db, one)
    head.phone_owned = True
    now = utcnow()
    cap = Capture(
        owner_id=one,
        slug="sample",
        name="Scan",
        kind="video",
        metadata_={"origin": phone_access.ORIGIN},
        attribution=[],
    )
    db.add(cap)
    db.flush()
    job = build(db, cap.id)
    job.recipe = live_build.RECIPE
    db.add_all(
        [
            AgentCharge(scene_id=head.id, kind="model", provider="sample", reserved_microusd=7),
            DrawView(
                scene_id=head.id,
                request={"model": "worldverse"},
                camera={},
                created_at=now,
                deadline=now + timedelta(minutes=5),
                status="done",
                idempotency_key=uuid4(),
                reserved_micros=15,
                cost_micros=7,
                skipped=[],
            ),
            SceneScan(scene_id=head.id, joined=False),
            UsageEvent(owner_id=one, person_id=who, kind="build"),
            InviteDelivery(account_id=one, sender_id=who, address_hash="x" * 64),
            UsageEvent(owner_id=GUEST_ACCOUNT_ID, kind="scan"),
            AlertSpend(day=now.date(), micros=alert_spend.RESERVE),
            Account(),
        ]
    )
    db.commit()
    with Session(engine) as scoped:
        bind(scoped, two, None)
        if metric == "agent":
            assert (
                agent_money.daily_left(scoped, settings)
                == settings.agent_daily_cap_cents * agent_money.CENT - 7
            )
        if metric == "draw":
            assert (
                draw.remaining(scoped, settings, now, "worldverse")
                == settings.draw_daily_cap_cents * draw.CENT - 7
            )
        if metric == "average":
            assert draw.picture_usd(scoped, settings, now, "worldverse") == 7 / draw.USD
        if metric in ("phone", "room"):
            settings.api_phone_daily_captures = 1 if metric == "phone" else 2
            with pytest.raises(ConflictError):
                phone_access.creation_budget(scoped, settings, starting_scene=metric == "room")
        if metric == "live":
            assert live_build._today(scoped) == 1
        if metric == "build":
            settings.customer_daily_builds = 1
            with pytest.raises(RateLimited):
                usage.spend(scoped, settings, two, "build", person_id=who)
        if metric == "signups":
            settings.customer_new_accounts_per_day = 2
            with pytest.raises(RateLimited):
                usage.admit_new_account(scoped, settings)
        if metric in ("teams", "owner"):
            settings.new_teams_per_day = 2 if metric == "teams" else 10
            settings.customer_owned_teams = 2 if metric == "owner" else 10
            assert two != other
            with pytest.raises(RateLimited):
                usage.admit_team(scoped, settings, who)
        if metric in ("sender", "address"):
            setattr(settings, f"invite_{metric}_per_day", 1)
            with pytest.raises(RateLimited):
                usage.reserve_delivery(scoped, settings, two, who, "x" * 64)
        if metric == "alerts":
            settings.alerts_daily_cap_cents = 1
            assert not alert_spend.left(scoped, settings, now)
        if metric == "guest":
            assert guest_scans.used_today(scoped) == 1
        if metric == "places":
            settings.organization_plans = {"sample": {"places": 1}}
            db.get_one(Account, one).plan = "sample"
            db.commit()
            with Session(engine) as pin:
                bind(pin, one, uuid4())
                with pytest.raises(RateLimited):
                    usage.admit_new_place(pin, settings, one)


def test_helpers(engine: Engine, protected: None) -> None:
    with engine.connect() as c:
        for name in ("teloverse_total", "teloverse_hidden"):
            assert c.scalar(
                text("""SELECT prosecdef AND EXISTS (SELECT FROM unnest(proconfig) AS cfg
                 WHERE replace(cfg,' ','')='search_path=pg_catalog,pg_temp')
               AND NOT EXISTS(SELECT FROM aclexplode(proacl) WHERE grantee=0)
               FROM pg_proc WHERE proname=:name AND pronamespace='public'::regnamespace"""),
                dict(name=name),
            )
        with pytest.raises(DBAPIError, match="Unknown total"):
            c.execute(text("select public.teloverse_total('unknown',now(),null,null)"))


@pytest.mark.parametrize("metric", ["dailyBuilds", "ownedTeams"])
def test_personal_cap(
    metric: str, api: TestClient, db: Session, engine: Engine, protected: None
) -> None:
    settings = state(api).settings
    settings.organization_plans = {"sample": {metric: 0}}
    h = login(api, "member")
    me = profile(api, h)
    who = UUID(me["id"])
    other = UUID(team(api, h)["X-Organization"])
    home = db.get_one(Account, UUID(me["organization"]["id"]))
    home.plan = "sample"
    db.commit()
    with Session(engine) as scoped:
        bind(scoped, other, None)
        with pytest.raises(RateLimited):
            if metric == "dailyBuilds":
                usage.spend(scoped, settings, other, "build", person_id=who)
            else:
                usage.admit_owner(scoped, settings, who)


@pytest.mark.parametrize("surface", ["reports", "guest-scans"])
def test_public_cap(
    surface: str, api: TestClient, protected: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both organizations hit the existing gate. Anonymous intake shares one queue.
    s = state(api).settings
    s.tenant_rls = True
    s.guest_scans = True
    s.reports_daily_cap = 1
    s.api_client_ip_header = "X-Test-Source"
    monkeypatch.setattr(guest_scans, "MAX_PLACES_PER_DAY", 1)
    codes = []
    for person in ["first", "second"]:
        headers = login(api, person)
        result = api.post(
            "/api/v1/" + surface,
            headers=headers,
            json={"reason": "sample"} if surface == "reports" else None,
        )
        codes.append(result.status_code)
    assert codes == [403, 403]
    codes = [
        api.post(
            "/api/v1/" + surface,
            headers={"X-Test-Source": f"192.0.2.{i}"},
            json={"reason": "sample"} if surface == "reports" else None,
        ).status_code
        for i in (1, 2)
    ]
    assert codes == ([202, 503] if surface == "reports" else [201, 429])
