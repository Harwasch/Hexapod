"""What all alert checks together cost on each day."""

from alembic import op

revision = "0067_alert_spend"
down_revision = "0066_scene_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE alert_spend (day date PRIMARY KEY, micros bigint NOT NULL)")


def downgrade() -> None:
    op.execute("DROP TABLE alert_spend")
