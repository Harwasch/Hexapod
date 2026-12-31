"""Keep choices, pending erasures and private download jobs separate from legacy writers."""

from alembic import op
from app import account_migration as online

revision = "0079_data_rights"
down_revision = "0078_signin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    online.boundary()
    online.step(
        _schema,
        "scenes, agent_runs IN SHARE ROW EXCLUSIVE",
        "captures, accounts IN ACCESS EXCLUSIVE",
        "people IN SHARE ROW EXCLUSIVE",
    )


def _schema() -> None:
    op.execute("ALTER TABLE accounts ADD COLUMN sweep_requested boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE captures ADD COLUMN recording_expired_at timestamptz")
    op.execute("""
        CREATE TABLE consents (
          id uuid PRIMARY KEY,
          person_id uuid REFERENCES people ON DELETE CASCADE,
          guest_id uuid REFERENCES scenes ON DELETE CASCADE,
          guest_capture_id uuid REFERENCES captures ON DELETE CASCADE,
          CHECK (num_nonnulls(person_id,guest_id,guest_capture_id)=1),
          document varchar(64) NOT NULL, version varchar(64) NOT NULL,
          surface varchar(16) NOT NULL, at timestamptz NOT NULL, withdrawn_at timestamptz
        )
    """)
    for who in ("person", "guest"):
        op.execute(f"""CREATE UNIQUE INDEX current_{who}_consent ON consents
                   ({who}_id,document) WHERE withdrawn_at IS NULL""")
    op.execute("""
        CREATE TABLE agent_permissions (
          scene_id uuid NOT NULL REFERENCES scenes ON DELETE CASCADE,
          purpose varchar(16) NOT NULL CHECK (purpose IN ('modeling','alerts')),
          PRIMARY KEY (scene_id, purpose),
          consent_id uuid NOT NULL REFERENCES consents ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE data_exports (
          id uuid PRIMARY KEY, person_id uuid UNIQUE NOT NULL REFERENCES people ON DELETE CASCADE,
          account_id uuid NOT NULL,
          state varchar(16) NOT NULL, created_at timestamptz NOT NULL,
          lease_until timestamptz, expires_at timestamptz, parts uuid[] NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE account_erasures (
          account_id uuid PRIMARY KEY REFERENCES accounts ON DELETE CASCADE,
          person_id uuid UNIQUE NOT NULL REFERENCES people ON DELETE CASCADE,
          first_failure timestamptz, attempts integer NOT NULL DEFAULT 0, next_try timestamptz,
          subject varchar(512) NOT NULL, email varchar(320), requested_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE deletion_notices (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          attempts integer NOT NULL DEFAULT 0, next_try timestamptz,
          email varchar(320) NOT NULL, event varchar(16) NOT NULL, at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE expired_principals (
          principal_id varchar(64) PRIMARY KEY, until_at timestamptz NOT NULL
        )
    """)

    op.execute("""
        CREATE TABLE run_permissions (
          run_id uuid PRIMARY KEY REFERENCES agent_runs ON DELETE CASCADE,
          consent_id uuid NOT NULL REFERENCES consents ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION protect_audit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF current_user = 'teloverse_retention' AND TG_OP IN ('DELETE','UPDATE') THEN
            RETURN NULL;
          END IF;
          IF TG_OP = 'UPDATE' AND pg_trigger_depth() = 2 AND
             current_user = pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid=TG_RELID)) THEN
            RETURN NULL;
          END IF;
          RAISE EXCEPTION 'audit_events is append-only';
        END $$
    """)
    op.execute("""
        CREATE FUNCTION redact_person_activity() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = pg_catalog AS $$
        BEGIN
          IF EXISTS(SELECT FROM public.account_erasures WHERE person_id=OLD.id) THEN
            UPDATE public.audit_events SET actor_id=NULL, ip=NULL, user_agent=NULL
              WHERE actor_id=OLD.id AND actor_kind IN ('person','staff');
            UPDATE public.audit_events SET target_id=NULL WHERE target_id=OLD.id;
          END IF;
          RETURN OLD;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER redact_person BEFORE DELETE ON people
        FOR EACH ROW EXECUTE FUNCTION redact_person_activity()
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE accounts DROP COLUMN sweep_requested")
    op.execute("ALTER TABLE captures DROP COLUMN recording_expired_at")
    op.execute("DROP TRIGGER redact_person ON people")
    op.execute("DROP FUNCTION redact_person_activity()")
    op.execute("""
        CREATE OR REPLACE FUNCTION protect_audit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF current_user <> 'teloverse_retention' OR TG_OP <> 'DELETE' THEN
            RAISE EXCEPTION 'audit_events is append-only';
          END IF;
          RETURN NULL;
        END $$
    """)
    for name in (
        "run_permissions",
        "expired_principals",
        "deletion_notices",
        "account_erasures",
        "data_exports",
        "agent_permissions",
        "consents",
    ):
        op.drop_table(name)
