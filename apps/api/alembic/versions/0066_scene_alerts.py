"""Alerts in the owner's own words, and how often each place was checked for them."""

from alembic import op

revision = "0066_scene_alerts"
down_revision = "0064_sensor_presence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE scene_alerts (
            id uuid PRIMARY KEY,
            scene_id uuid NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
            text varchar(120) NOT NULL,
            notify boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL);
        CREATE INDEX ix_scene_alerts_scene_id ON scene_alerts (scene_id);
        CREATE TABLE alert_checks (
            scene_id uuid NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
            day date NOT NULL,
            checks integer NOT NULL,
            PRIMARY KEY (scene_id, day));
    """)


def downgrade() -> None:
    op.execute("DROP TABLE alert_checks; DROP TABLE scene_alerts")
