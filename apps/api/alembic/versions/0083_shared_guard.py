"""Serialize membership and deletion and record spent sign-in proofs."""

from alembic import op
from app import account_migration as online

revision = "0083_shared_guard"
down_revision = "0082_tenant_scope"
branch_labels = None
depends_on = None

_TABLES = "accounts, memberships, people, scenes"
_TRIGGERS = {
    "accounts": "UPDATE OF deleted_at OR DELETE",
    "scenes": "UPDATE OF deleted_at OR DELETE",
    "memberships": "INSERT OR UPDATE OF account_id, person_id",
    "people": "UPDATE OF deleted_at",
}


def _install() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS public.spent_signins (
            digest bytea PRIMARY KEY, expires_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS spent_signins_expiry ON public.spent_signins(expires_at)
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION public.expire_spent_signins()
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
            DELETE FROM public.spent_signins WHERE expires_at <= statement_timestamp()
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.expire_spent_signins() FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
            IF to_regrole('teloverse_app') IS NOT NULL THEN
                GRANT INSERT ON public.spent_signins TO teloverse_app;
                GRANT EXECUTE ON FUNCTION public.expire_spent_signins() TO teloverse_app;
            END IF;
            IF to_regrole('teloverse_tenant') IS NOT NULL AND
               (SELECT relrowsecurity FROM pg_class WHERE oid='public.scenes'::regclass) THEN
                GRANT INSERT ON public.spent_signins TO teloverse_tenant;
            END IF;
        END $$
    """)
    # A new row version serializes admission even for repeatable-read writers.
    # The functions run as the table owner so all memberships count under RLS.
    op.execute("""
        CREATE OR REPLACE FUNCTION public.guard_organization()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            org uuid;
            team boolean;
            pending boolean;
        BEGIN
            IF TG_TABLE_NAME = 'memberships' THEN
                UPDATE public.accounts SET name=name WHERE id=NEW.account_id
                    RETURNING deleted_at IS NOT NULL INTO pending;
                IF NOT pending THEN RETURN NEW; END IF;
                -- A legacy binding can be reconciled for a deleted person.
                PERFORM FROM public.people WHERE id=NEW.person_id AND deleted_at IS NOT NULL
                    FOR SHARE SKIP LOCKED;
                IF FOUND THEN RETURN NEW; END IF;
            ELSIF TG_TABLE_NAME = 'people' THEN
                IF OLD.deleted_at IS NULL OR NEW.deleted_at IS NOT NULL THEN RETURN NEW; END IF;
                FOR org IN SELECT account_id FROM public.memberships
                           WHERE person_id=NEW.id ORDER BY account_id LOOP
                    -- Restoration normally owns these locks before taking the person lock.
                    PERFORM FROM public.accounts WHERE id=org FOR NO KEY UPDATE SKIP LOCKED;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'Organization busy'
                            USING ERRCODE='23514', CONSTRAINT='shared_organization';
                    END IF;
                    -- A personal restoration leaves an explicit team deletion in place.
                    UPDATE public.accounts SET name=name WHERE id=org
                        RETURNING deleted_at IS NOT NULL AND
                            (kind <> 'team' OR settings->>'ownerDeletion' IS DISTINCT FROM 'true')
                        INTO pending;
                    IF pending AND EXISTS (
                        SELECT FROM public.memberships m JOIN public.people p ON p.id=m.person_id
                        WHERE m.account_id=org AND p.deleted_at IS NULL AND p.id<>NEW.id
                    ) THEN
                        RAISE EXCEPTION 'Shared organization'
                            USING ERRCODE='23514', CONSTRAINT='shared_organization';
                    END IF;
                END LOOP;
                RETURN NEW;
            ELSE
                IF TG_OP='UPDATE' AND (NEW.deleted_at IS NULL OR OLD.deleted_at IS NOT NULL)
                THEN RETURN NEW; END IF;
                IF TG_TABLE_NAME='scenes' THEN
                    org := OLD.owner_id;
                    SELECT kind='team', deleted_at IS NOT NULL INTO team, pending
                        FROM public.accounts WHERE id=org;
                    IF NOT pending THEN RETURN COALESCE(NEW, OLD); END IF;
                ELSE
                    org := OLD.id;
                    team := OLD.kind='team';
                END IF;
                IF team AND org::text = ANY(string_to_array(
                    current_setting('teloverse.owner_deletions', true), ','
                )) THEN RETURN COALESCE(NEW, OLD); END IF;
                IF NOT EXISTS (
                    SELECT FROM public.memberships m JOIN public.people p ON p.id=m.person_id
                    WHERE m.account_id=org AND p.deleted_at IS NULL OFFSET 1
                ) THEN RETURN COALESCE(NEW, OLD); END IF;
            END IF;
            RAISE EXCEPTION 'Shared organization'
                USING ERRCODE='23514', CONSTRAINT='shared_organization';
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.guard_organization() FROM PUBLIC")
    for table, events in _TRIGGERS.items():
        op.execute(f"""
            CREATE OR REPLACE TRIGGER guard_organization BEFORE {events} ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.guard_organization()
        """)


def upgrade() -> None:
    online.boundary()
    online.step(_install, _TABLES + " IN SHARE ROW EXCLUSIVE")


def _remove() -> None:
    for table in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS guard_organization ON public.{table}")
    op.execute("DROP FUNCTION IF EXISTS public.guard_organization()")
    op.execute("DROP FUNCTION IF EXISTS public.expire_spent_signins()")
    op.execute("DROP TABLE IF EXISTS public.spent_signins")


def downgrade() -> None:
    online.boundary()
    online.step(_remove, _TABLES + " IN ACCESS EXCLUSIVE")
