"""Explicit operator step after 0082. Only static SQL identifiers defined here."""

import argparse

from sqlalchemy import Connection, text

from app.db import get_engine
from app.models.account import GUEST_ACCOUNT_ID
from app.scripts.tenant_forecast import install_forecast
from app.scripts.tenant_keys import install_keys
from app.services.tenant_totals import install_totals

TENANT = "nullif(current_setting('teloverse.tenant',true),'')::uuid"
PLACE = "nullif(current_setting('teloverse.place',true),'')::uuid"
OWNER = f"owner_id = {TENANT}"
ORG = f"account_id = {TENANT} AND {PLACE} IS NULL"
# The guest camera locks its shared account and records one usage event.
BUDGET = f"({PLACE} IS NULL OR {TENANT}='{GUEST_ACCOUNT_ID}'::uuid)"
SCENE = "scene_id IN (SELECT id FROM public.scenes)"
CAPTURE = "capture_id IN (SELECT id FROM public.captures)"
JOB = "job_id IN (SELECT id FROM public.jobs)"
SITE = "site_id IN (SELECT id FROM public.sites)"
# Identity records belong to the gate and the sign-in, staff and retention services.
# An organization or place alone never authorizes reading one.
IDENTITY_ONLY = {
    "staff",
    "signin_links",
    "signin_sessions",
    "signin_recovery",
    "deletion_notices",
    "expired_principals",
    "account_erasures",
}
PERSON = "nullif(current_setting('teloverse.person',true),'')::uuid"
POLICIES = {
    **dict.fromkeys(IDENTITY_ONLY, "NOT EXISTS (SELECT 1)"),
    "signin_policy": ORG,
    "signin_removed": ORG,
    "data_exports": f"{ORG} AND person_id={PERSON}",
    "consents": f"""(person_id={PERSON} AND person_id IN (SELECT person_id FROM public.memberships))
                    OR guest_id IN (SELECT id FROM public.scenes)
                    OR guest_capture_id IN (SELECT id FROM public.captures)""",  # noqa: S608 - static policy fragments
    # Before approval a bridge has no place. Its random request ticket is the
    # only lookup authority. Once attached, only the place policy applies.
    "place_pairings": f"""{SCENE} OR (scene_id IS NULL AND {PLACE} IS NULL
        AND request_hash=nullif(current_setting('teloverse.bridge',true),''))""",
    "agent_permissions": SCENE,
    "run_permissions": "run_id IN (SELECT id FROM public.agent_runs)",
    "captures": f"""{OWNER} AND ({PLACE} IS NULL OR metadata->>'sceneId'={PLACE}::text
        OR metadata->>'liveScan' IN (SELECT id::text FROM public.scene_scans)
        OR id IN (SELECT capture_id FROM public.scene_scans)
        OR id IN (SELECT capture_id FROM public.scenes))""",  # noqa: S608 - static policy fragments
    "agent_runs": f"{OWNER} AND ({PLACE} IS NULL OR scene_id={PLACE})",
    "usage_events": f"{OWNER} AND {BUDGET}",
    "accounts": f"id = {TENANT} AND {BUDGET}",
    "scenes": f"{OWNER} AND ({PLACE} IS NULL OR id = {PLACE})",
    **dict.fromkeys(
        [
            "sites",
            "place_keys",
            "support_grants",
            "access_log",
            "deletion_receipts",
            "scan_requests",
            "agent_credits",
        ],
        f"{OWNER} AND {PLACE} IS NULL",
    ),
    **dict.fromkeys(
        [
            "memberships",
            "organization_invites",
            "place_shares",
            "invite_deliveries",
            "audit_events",
        ],
        ORG,
    ),
    "people": "id IN (SELECT person_id FROM public.memberships)",
    "share_sessions": "share_id IN (SELECT id FROM public.place_shares)",
    **dict.fromkeys(
        [
            "scene_scans",
            "scene_sensors",
            "scene_alerts",
            "alert_checks",
            "scene_versions",
            "scene_elements",
            "scene_events",
            "scene_previews",
            "tapo_bridges",
            "phone_places",
            "place_links",
            "scene_placements",
            "scene_nudges",
            "agent_steps",
            "agent_consents",
            "agent_charges",
            "draw_views",
            "scene_library",
            "sim_scenes",
        ],
        SCENE,
    ),
    **dict.fromkeys(
        ["sensor_calibrations", "sensor_presence", "placement_attempts"],
        "sensor_id IN (SELECT id FROM public.scene_sensors)",
    ),
    **dict.fromkeys(["capture_devices", "capture_files", "scan_entities", "jobs"], CAPTURE),
    "job_steps": JOB,
    "photo_poses": f"{CAPTURE} AND {JOB}",
    "artifacts": "job_step_id IN (SELECT id FROM public.job_steps)",
    "bundle_segments": """bundle_id IN (SELECT id FROM public.scene_scans) OR
        EXISTS (SELECT 1 FROM public.captures WHERE slug='hex-'||bundle_id::text)""",
    "ask_runs": f"{CAPTURE} OR (capture_id IS NULL AND {SITE})",
    **dict.fromkeys(
        ["site_frames", "site_check_targets", "assets", "epochs", "camera_bookmarks"], SITE
    ),
    "epoch_maps": "epoch_id IN (SELECT id FROM public.epochs)",
}


def sequences(c: Connection, *, grant: bool) -> None:
    # Include serial and identity columns, even when a sequence was renamed.
    names = c.scalars(
        text("""
        SELECT format('%I.%I', ns.nspname, seq.relname)
        FROM pg_class AS seq JOIN pg_namespace ns ON ns.oid = seq.relnamespace
        JOIN pg_depend d ON d.objid = seq.oid AND d.classid='pg_class'::regclass
        JOIN pg_class t ON t.oid = d.refobjid AND d.refclassid='pg_class'::regclass
        WHERE seq.relkind='S' AND d.deptype IN ('a','i') AND d.refobjsubid > 0
          AND t.relnamespace='public'::regnamespace AND t.relname=ANY(:tables)
    """),
        dict(tables=list(POLICIES)),
    )
    for name in names:
        if grant:
            c.exec_driver_sql(f"GRANT USAGE ON SEQUENCE {name} TO teloverse_tenant")
        else:
            c.exec_driver_sql(f"REVOKE USAGE ON SEQUENCE {name} FROM teloverse_tenant")


def install(c: Connection) -> None:
    safe = c.scalar(
        text("""SELECT NOT (rolsuper OR rolbypassrls OR rolcanlogin OR rolcreaterole
            OR rolcreatedb OR rolreplication)
        AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=pg_roles.oid)
        AND NOT EXISTS (
            SELECT FROM pg_class t
            WHERE t.relnamespace='public'::regnamespace
            AND (t.relname=ANY(:tables) OR t.relname IN ('property_answer_memory','property_entity_memory'))
            AND has_table_privilege(pg_roles.oid, t.oid,
                'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        )
        FROM pg_roles WHERE rolname='teloverse_tenant'"""),
        dict(tables=list(POLICIES)),
    )
    if not safe:
        raise ValueError("Create an unprivileged NOLOGIN tenant role first")
    for table, condition in POLICIES.items():
        if c.scalar(
            text("""SELECT relrowsecurity OR relowner='teloverse_tenant'::regrole
            OR EXISTS (SELECT FROM pg_policy WHERE polrelid=pg_class.oid)
            FROM pg_class WHERE oid=to_regclass(:name)"""),
            dict(name="public." + table),
        ):
            raise ValueError("Review existing ownership and policies before install")
        privileges = (
            "SELECT, INSERT" if table == "audit_events" else "SELECT, INSERT, UPDATE, DELETE"
        )
        if table in IDENTITY_ONLY or table in {"signin_policy", "signin_removed"}:
            privileges = "SELECT"
        # On install and removal, take the policy lock before changing grants.
        # Maintenance can hold a table lock while updating the same catalog row.
        # Gate, migration, identity and worker connections retain their existing grants.
        command = "ALL"
        if table == "audit_events":
            command = "SELECT"
            c.exec_driver_sql(
                f"CREATE POLICY append_event ON public.audit_events FOR INSERT "
                f"TO teloverse_tenant WITH CHECK (account_id = {TENANT})"
            )
            c.exec_driver_sql(
                "CREATE POLICY retain_events ON public.audit_events "
                "USING (current_user <> 'teloverse_tenant')"
            )
        c.exec_driver_sql(
            f"CREATE POLICY scoped ON public.{table} FOR {command} "
            f"USING (current_user <> 'teloverse_tenant' OR ({condition}))"
        )
        c.exec_driver_sql(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        c.exec_driver_sql(f"GRANT {privileges} ON public.{table} TO teloverse_tenant")
    install_totals(c)
    install_forecast(c)
    install_keys(c)
    c.exec_driver_sql("GRANT INSERT ON public.spent_signins TO teloverse_tenant")
    sequences(c, grant=True)
    # Only the ids already present in a movement event of the pinned source.
    c.execute(
        text("""
        CREATE FUNCTION public.teloverse_hidden()
        RETURNS TABLE(scan_id uuid, sensor_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
          SELECT v.id, CASE WHEN e.kind='departed' THEN
              (e.payload->'scan'->>'sensorId')::uuid END
          FROM public.scene_events e
          JOIN public.scenes s ON e.scene_id=s.id
          JOIN public.scene_scans v ON v.id=(e.payload->'scan'->>'id')::uuid
          WHERE s.id=nullif(current_setting('teloverse.place',true),'')::uuid
            AND s.owner_id=nullif(current_setting('teloverse.tenant',true),'')::uuid
            AND e.kind IN ('departed','arrived') AND v.deleted_at IS NOT NULL
        $$;
        REVOKE ALL ON FUNCTION public.teloverse_hidden() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION public.teloverse_hidden() TO teloverse_tenant;
    """)
    )


def uninstall(c: Connection) -> None:
    for table in POLICIES:
        c.exec_driver_sql(f"DROP POLICY scoped ON public.{table}")
        c.exec_driver_sql(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
        c.exec_driver_sql(f"REVOKE ALL ON public.{table} FROM teloverse_tenant")
    c.exec_driver_sql("DROP POLICY IF EXISTS append_event ON public.audit_events")
    c.exec_driver_sql("DROP POLICY IF EXISTS retain_events ON public.audit_events")
    c.exec_driver_sql("REVOKE INSERT ON public.spent_signins FROM teloverse_tenant")
    sequences(c, grant=False)
    c.exec_driver_sql("DROP FUNCTION IF EXISTS public.teloverse_run_key(uuid,boolean)")
    c.exec_driver_sql("DROP FUNCTION IF EXISTS public.teloverse_camera(uuid,text)")
    c.exec_driver_sql("DROP FUNCTION IF EXISTS public.teloverse_forecast(uuid)")
    c.exec_driver_sql("DROP FUNCTION public.teloverse_total(text,timestamptz,uuid,text)")
    c.execute(text("DROP FUNCTION public.teloverse_hidden()"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["install", "uninstall"])
    args = parser.parse_args()
    with get_engine().begin() as c:
        (install if args.operation == "install" else uninstall)(c)


if __name__ == "__main__":
    main()
