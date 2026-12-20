"""Keep Build intent independent of the raw archive's arrival."""

from alembic import op

revision = "0042_t3"
down_revision = "0042_t2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE scenes
      ADD COLUMN stopped_at timestamptz,
      ADD COLUMN phone_owned boolean NOT NULL DEFAULT false,
      ADD COLUMN quality varchar CHECK (quality IN ('fast', 'high', 'max')),
      ADD COLUMN keep_improving boolean NOT NULL DEFAULT false,
      ADD COLUMN build_job_id uuid REFERENCES jobs ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE scenes DROP COLUMN stopped_at, DROP COLUMN phone_owned,
      DROP COLUMN quality, DROP COLUMN keep_improving, DROP COLUMN build_job_id;
    """)
