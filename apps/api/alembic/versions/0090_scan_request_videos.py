"""A quick video of the space, sent from a phone and kept with a scan request."""

import sqlalchemy as sa

from alembic import op

revision = "0090_scan_request_videos"
down_revision = "0076_retention_passes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_requests", sa.Column("video_token_hash", sa.String(64), nullable=True))
    op.add_column("scan_requests", sa.Column("video_key", sa.Text, nullable=True))
    op.add_column("scan_requests", sa.Column("video_upload_id", sa.Text, nullable=True))
    op.add_column("scan_requests", sa.Column("video_bytes", sa.BigInteger, nullable=True))
    op.add_column(
        "scan_requests",
        sa.Column("video_received_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_unique_constraint(
        "uq_scan_requests_video_token_hash", "scan_requests", ["video_token_hash"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_scan_requests_video_token_hash", "scan_requests")
    for name in ("received_at", "bytes", "upload_id", "key", "token_hash"):
        op.drop_column("scan_requests", f"video_{name}")
