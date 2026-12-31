from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine, text

from app.scripts.tenant_security import POLICIES
from tests.test_ops_rls import protected as protected


def test_walk(engine: Engine, protected: None) -> None:
    ids = {name: uuid4() for name in POLICIES}
    assert len(ids) == 70
    private = {
        "staff",
        "signin_links",
        "signin_sessions",
        "signin_recovery",
        "deletion_notices",
        "expired_principals",
        "account_erasures",
    }
    other_scan = uuid4()
    with engine.connect() as c:
        for sql in Path("tests/ops_rows.sql").read_text().split(";"):
            if sql.strip():
                c.execute(text(sql), ids | {"other_scan": other_scan})
        for name in private:
            assert c.exec_driver_sql(f"SELECT count(*) FROM public.{name}").scalar_one() >= 1
        c.execute(text("select set_config('teloverse.person',:p,true)"), dict(p=str(ids["people"])))
        for org in (None, uuid4(), ids["accounts"]):
            with c.begin_nested() as save:
                if org:
                    c.execute(text("SELECT public.teloverse_scope(:org,NULL)"), dict(org=org))
                else:
                    c.execute(text("SET LOCAL ROLE teloverse_tenant"))
                for name in ids:
                    assert c.exec_driver_sql(
                        f"SELECT count(*) FROM public.{name}"
                    ).scalar_one() == int(org == ids["accounts"] and name not in private) * (
                        2 if name == "scene_scans" else 1
                    ), name
                save.rollback()
        c.execute(
            text(
                """INSERT INTO public.captures (id,owner_id,name,slug,status,kind,metadata)
                VALUES (gen_random_uuid(),:accounts,'test','other','awaiting-files','video',
                    jsonb_build_object('sceneId',gen_random_uuid()))"""
            ),
            ids,
        )
        c.execute(text("SELECT public.teloverse_scope(:accounts,:scenes)"), ids)
        for name in [
            "accounts",
            "usage_events",
            "people",
            "memberships",
            "signin_policy",
            "signin_removed",
            "data_exports",
            "consents",
            *private,
            "organization_invites",
            "invite_deliveries",
            "place_shares",
            "audit_events",
            "sites",
            "place_keys",
            "agent_credits",
            "scan_requests",
            "support_grants",
            "access_log",
            "deletion_receipts",
        ]:
            assert not c.exec_driver_sql(f"SELECT count(*) FROM public.{name}").scalar_one(), name
        assert c.scalar(text("SELECT count(*) FROM captures")) == 1
        assert c.scalar(text("SELECT count(*) FROM agent_runs")) == 1
        c.execute(text("SELECT set_config('teloverse.place',:pin,true)"), dict(pin=str(uuid4())))
        assert not c.scalar(text("SELECT count(*) FROM agent_runs"))
        assert not c.scalar(text("SELECT count(*) FROM captures"))
