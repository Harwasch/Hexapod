"""Keep accounts as tenants and separate the people who can act for them."""

from functools import partial

from sqlalchemy import text

from alembic import op
from app import account_migration as online

revision = "0077_organizations"
down_revision = "0091_photo_poses"
branch_labels = None
depends_on = None


def upgrade() -> None:
    online.boundary()
    db = op.get_bind()
    # The schema is one atomic unit. Its tables and columns either all exist
    # or none do. No validation, backfill or existing-table index in this unit.
    if op.get_context().as_sql or not db.scalar(text("SELECT to_regclass('public.memberships')")):
        online.step(
            _schema,
            # Also check later DDL targets now, before committing any account changes.
            "scenes, captures, usage_events, place_keys, scan_requests, accounts, "
            "agent_runs, deletion_receipts IN ACCESS EXCLUSIVE",
        )
    online.boundary()
    for table, key in (
        ("accounts", "kind_check"),
        ("usage_events", "person_id_fkey"),
        ("captures", "build_person_id_fkey"),
        ("place_keys", "issued_by_fkey"),
        ("scan_requests", "requested_by_fkey"),
        ("scan_requests", "owner_id_fkey"),
    ):
        online.step(partial(op.execute, f"ALTER TABLE {table} VALIDATE CONSTRAINT {table}_{key}"))
        online.boundary()
    _backfill()
    online.index("CREATE INDEX usage_person ON usage_events (person_id, kind, at)")


def _backfill() -> None:
    # Insert a person and their initial membership together. Legacy writers
    # can still sign up between batches. Reconciliation runs before activation.
    sql = """
        WITH batch AS (
          SELECT * FROM accounts WHERE principal_id IS NOT NULL
            AND (CAST(:after AS uuid) IS NULL OR id > CAST(:after AS uuid))
          ORDER BY id LIMIT 256 FOR SHARE
        ), added AS (
          INSERT INTO people (id,principal_id,email,age_confirmed_at,age_minimum,created_at,deleted_at,last_account_id,legacy_account_id,founder_checked)
          SELECT gen_random_uuid(),principal_id,email,age_confirmed_at,age_minimum,created_at,deleted_at,id,id,id='00000000-0000-0000-0000-00000000f001'
            FROM batch ON CONFLICT (principal_id) DO NOTHING
          RETURNING id,last_account_id,created_at
        ), owners AS (
          INSERT INTO memberships (account_id,person_id,role,joined_at)
          SELECT last_account_id,id,'owner',created_at FROM added
        )
        SELECT id FROM batch ORDER BY id DESC LIMIT 1
    """
    if op.get_context().as_sql:
        op.execute(sql.replace(":after", "NULL").replace("LIMIT 256", ""))
        return
    after = None

    def batch() -> None:
        nonlocal after
        after = op.get_bind().scalar(text(sql), {"after": after})

    while True:
        online.step(batch)
        online.boundary()
        if after is None:
            break


def _schema() -> None:
    op.execute("""
        ALTER TABLE accounts
          ADD name varchar(100) NOT NULL DEFAULT 'Personal',
          ADD kind varchar(16) NOT NULL DEFAULT 'personal',
          ADD CONSTRAINT accounts_kind_check CHECK (kind IN ('personal','team')) NOT VALID,
          ADD settings jsonb NOT NULL DEFAULT '{}',
          ADD suspended_at timestamptz,
          ADD suspension_reason text,
          ADD owner_required boolean NOT NULL DEFAULT false,
          ADD plan varchar(64) NOT NULL DEFAULT 'default'
    """)
    op.execute("""
        CREATE TABLE people (
            id uuid PRIMARY KEY,
            principal_id varchar(64) UNIQUE NOT NULL,
            email varchar(320),
            name varchar(100) NOT NULL DEFAULT '',
            photo_key text,
            age_confirmed_at timestamptz,
            age_minimum smallint,
            created_at timestamptz NOT NULL,
            deleted_at timestamptz,
            last_account_id uuid REFERENCES accounts ON DELETE SET NULL,
            legacy_account_id uuid,
            founder_granted boolean NOT NULL DEFAULT false,
            founder_checked boolean NOT NULL DEFAULT false
        )
    """)
    op.execute("""
        CREATE TABLE memberships (
            account_id uuid REFERENCES accounts ON DELETE CASCADE,
            person_id uuid REFERENCES people ON DELETE CASCADE,
            role varchar(16) NOT NULL CHECK (role IN ('owner','admin','editor','viewer')),
            joined_at timestamptz NOT NULL,
            ownership_notice_id uuid,
            PRIMARY KEY (account_id,person_id)
        )
    """)
    op.create_index("ix_memberships_person_id", "memberships", ["person_id"])
    # Earlier clients submit anonymous requests and need no new fields.
    op.execute("""
        ALTER TABLE scan_requests
          ADD owner_id uuid,
          ADD CONSTRAINT scan_requests_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES accounts ON DELETE SET NULL NOT VALID,
          ADD requested_by uuid,
          ADD CONSTRAINT scan_requests_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES people ON DELETE SET NULL NOT VALID
    """)
    op.execute("""
        CREATE TABLE organization_invites (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
            email varchar(320) NOT NULL,
            role varchar(16) NOT NULL CHECK (role IN ('owner','admin','editor','viewer')),
            invited_by uuid NOT NULL REFERENCES people ON DELETE CASCADE,
            token_hash varchar(64) UNIQUE NOT NULL,
            expires_at timestamptz NOT NULL,
            UNIQUE (account_id,email)
        )
    """)
    op.execute("""
        CREATE TABLE place_shares (
            id uuid PRIMARY KEY,
            scene_id uuid NOT NULL REFERENCES scenes ON DELETE CASCADE,
            account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
            email varchar(320),
            person_id uuid REFERENCES people ON DELETE CASCADE,
            role varchar(16) NOT NULL CHECK (role IN ('editor','viewer')),
            token_hash varchar(64) UNIQUE,
            expires_at timestamptz,
            UNIQUE (scene_id,email),
            CHECK ((email IS NOT NULL AND token_hash IS NULL AND expires_at IS NULL)
                OR (email IS NULL AND person_id IS NULL AND role='viewer' AND expires_at IS NOT NULL
                    AND token_hash IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE share_sessions (
            session_hash varchar(64) PRIMARY KEY,
            share_id uuid NOT NULL REFERENCES place_shares ON DELETE CASCADE
        )
    """)
    op.create_index("ix_share_sessions_share_id", "share_sessions", ["share_id"])
    op.execute("""
        ALTER TABLE place_keys ADD service_issued boolean NOT NULL DEFAULT false, ADD issued_by uuid,
          ADD CONSTRAINT place_keys_issued_by_fkey FOREIGN KEY (issued_by) REFERENCES people ON DELETE SET NULL NOT VALID
    """)
    op.execute("""
        ALTER TABLE captures ADD build_person_id uuid,
          ADD CONSTRAINT captures_build_person_id_fkey FOREIGN KEY (build_person_id) REFERENCES people ON DELETE SET NULL NOT VALID
    """)
    op.execute("""
        ALTER TABLE usage_events ADD person_id uuid,
          ADD CONSTRAINT usage_events_person_id_fkey FOREIGN KEY (person_id) REFERENCES people ON DELETE SET NULL NOT VALID
    """)
    op.execute("""
        CREATE TABLE invite_deliveries (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
            sender_id uuid NOT NULL REFERENCES people ON DELETE CASCADE,
            address_hash varchar(64) NOT NULL,
            sent_at timestamptz NOT NULL
        )
    """)
    op.create_index("ix_invite_deliveries_sent_at", "invite_deliveries", ["sent_at"])
    op.execute("""
        CREATE TABLE audit_events (
            id bigserial PRIMARY KEY,
            account_id uuid NOT NULL,
            actor_kind varchar(16) NOT NULL CHECK (actor_kind IN ('person','key','staff','system')),
            actor_id uuid,
            action varchar(64) NOT NULL,
            target_id uuid,
            ip varchar(64),
            user_agent varchar(160),
            at timestamptz NOT NULL DEFAULT now(),
            detail jsonb NOT NULL DEFAULT '{}' CHECK (octet_length(detail::text) <= 512)
        )
    """)
    op.create_index("audit_account_id", "audit_events", ["account_id", "id"])
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM PUBLIC")
    op.execute("""
        CREATE FUNCTION protect_audit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF current_user <> 'teloverse_retention' OR TG_OP <> 'DELETE' THEN
            RAISE EXCEPTION 'audit_events is append-only';
          END IF;
          RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION protect_audit()
    """)


def downgrade() -> None:
    op.drop_table("audit_events")
    op.execute("DROP FUNCTION protect_audit()")
    op.drop_column("scan_requests", "requested_by")
    op.drop_column("scan_requests", "owner_id")
    op.drop_table("invite_deliveries")
    op.drop_index("usage_person", table_name="usage_events")
    op.drop_column("usage_events", "person_id")
    op.drop_column("captures", "build_person_id")
    op.drop_column("place_keys", "service_issued")
    op.drop_column("place_keys", "issued_by")
    for table in (
        "share_sessions",
        "place_shares",
        "organization_invites",
        "memberships",
        "people",
    ):
        op.drop_table(table)
    for column in (
        "name",
        "kind",
        "settings",
        "suspended_at",
        "suspension_reason",
        "owner_required",
        "plan",
    ):
        op.drop_column("accounts", column)
