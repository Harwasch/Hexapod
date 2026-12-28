"""When each camera was in its room, for its line on the place's timeline."""

from alembic import op

revision = "0064_sensor_presence"
down_revision = "0063_bridge_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE sensor_presence (
            sensor_id uuid NOT NULL REFERENCES scene_sensors(id) ON DELETE CASCADE,
            started_at timestamptz NOT NULL,
            ended_at timestamptz NOT NULL,
            PRIMARY KEY (sensor_id, started_at));
    """)


def downgrade() -> None:
    op.execute("DROP TABLE sensor_presence")
