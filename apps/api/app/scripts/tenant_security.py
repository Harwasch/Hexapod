"""Explicit operator step after 0082. Only static SQL identifiers defined here."""

import argparse

from sqlalchemy import Connection, text

from app.db import get_engine

TENANT = "nullif(current_setting('teloverse.tenant',true),'')::uuid"
PLACE = "nullif(current_setting('teloverse.place',true),'')::uuid"
OWNER = f"owner_id = {TENANT}"
ORG = f"account_id = {TENANT}"
SCENE = "scene_id IN (SELECT id FROM public.scenes)"
CAPTURE = "capture_id IN (SELECT id FROM public.captures)"
SITE = "site_id IN (SELECT id FROM public.sites)"
POLICIES = {
    "accounts": f"id = {TENANT}",
    "scenes": f"{OWNER} AND ({PLACE} IS NULL OR id = {PLACE})",
    **dict.fromkeys(
        [
            "captures",
            "sites",
            "place_keys",
            "support_grants",
            "access_log",
            "deletion_receipts",
            "usage_events",
            "scan_requests",
            "agent_runs",
            "agent_credits",
        ],
        OWNER,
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
            "place_pairings",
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
    "job_steps": "job_id IN (SELECT id FROM public.jobs)",
    "photo_poses": f"{CAPTURE} AND job_id IN (SELECT id FROM public.jobs)",
    "artifacts": "job_step_id IN (SELECT id FROM public.job_steps)",
    "bundle_segments": """bundle_id IN (SELECT id FROM public.scene_scans) OR
        EXISTS (SELECT 1 FROM public.captures WHERE slug='hex-'||bundle_id::text)""",
    "ask_runs": f"{CAPTURE} OR (capture_id IS NULL AND {SITE})",
    **dict.fromkeys(
        ["site_frames", "site_check_targets", "assets", "epochs", "camera_bookmarks"], SITE
    ),
    "epoch_maps": "epoch_id IN (SELECT id FROM public.epochs)",
}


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
        c.exec_driver_sql(f"GRANT {privileges} ON public.{table} TO teloverse_tenant")
        # Gate, migration, identity and worker connections retain their existing grants.
        c.exec_driver_sql(
            f"CREATE POLICY scoped ON public.{table} USING (current_user <> 'teloverse_tenant' OR ({condition}))"
        )
        c.exec_driver_sql(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    c.exec_driver_sql("GRANT USAGE ON SEQUENCE public.audit_events_id_seq TO teloverse_tenant")


def uninstall(c: Connection) -> None:
    for table in POLICIES:
        c.exec_driver_sql(f"REVOKE ALL ON public.{table} FROM teloverse_tenant")
        c.exec_driver_sql(f"DROP POLICY scoped ON public.{table}")
        c.exec_driver_sql(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
    c.exec_driver_sql("REVOKE USAGE ON SEQUENCE public.audit_events_id_seq FROM teloverse_tenant")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["install", "uninstall"])
    args = parser.parse_args()
    with get_engine().begin() as c:
        (install if args.operation == "install" else uninstall)(c)


if __name__ == "__main__":
    main()
