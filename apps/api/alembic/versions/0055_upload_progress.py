"""Pin part boundaries per multipart and retain the phone's confirmed byte samples."""

import sqlalchemy as sa

from alembic import op

revision = "0055_upload_progress"
down_revision = "0054_place_scenes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("capture_files", sa.Column("part_size", sa.BigInteger()))
    op.add_column("scene_scans", sa.Column("upload_confirmed_bytes", sa.BigInteger()))
    op.add_column("scene_scans", sa.Column("upload_bytes_per_second", sa.Float()))


def downgrade() -> None:
    op.drop_column("scene_scans", "upload_bytes_per_second")
    op.drop_column("scene_scans", "upload_confirmed_bytes")
    op.drop_column("capture_files", "part_size")
