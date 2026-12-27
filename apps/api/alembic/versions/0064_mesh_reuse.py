"""Commit the private cache pointer with the visible scan revision."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0064_mesh_reuse"
down_revision = "0063_bridge_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scene_scans", sa.Column("mesh_cache", JSONB()))


def downgrade() -> None:
    op.drop_column("scene_scans", "mesh_cache")
