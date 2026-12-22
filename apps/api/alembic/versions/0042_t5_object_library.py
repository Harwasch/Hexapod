"""Keep class priors and checked observations independent of worker lifetimes."""

from alembic import op

revision = "0042_t5"
down_revision = "0042_t4"
branch_labels = depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE scene_library (
          scene_id uuid REFERENCES scenes ON DELETE CASCADE,
          kind varchar, key varchar, version integer,
          data jsonb NOT NULL,
          PRIMARY KEY (scene_id, kind, key, version)
        )
    """)


def downgrade() -> None:
    op.drop_table("scene_library")
