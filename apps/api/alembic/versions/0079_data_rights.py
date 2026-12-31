"""Keep choices, pending erasures and private download jobs separate from legacy writers."""

from alembic import op

revision = "0079_data_rights"
down_revision = "0077_organizations"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
          account_id uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
          state varchar(16) NOT NULL, created_at timestamptz NOT NULL,
          expires_at timestamptz, parts uuid[] NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE account_erasures (
          account_id uuid PRIMARY KEY REFERENCES accounts ON DELETE CASCADE,
          person_id uuid UNIQUE NOT NULL REFERENCES people ON DELETE CASCADE,
          subject varchar(512) NOT NULL, email varchar(320), requested_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE deletion_notices (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          email varchar(320) NOT NULL, event varchar(16) NOT NULL, at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE expired_principals (
          principal_id varchar(64) PRIMARY KEY, until_at timestamptz NOT NULL
        )
    """)


def downgrade() -> None:
    for name in (
        "expired_principals",
        "deletion_notices",
        "account_erasures",
        "data_exports",
        "agent_permissions",
        "consents",
    ):
        op.drop_table(name)
