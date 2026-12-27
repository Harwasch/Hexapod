"""Large scene previews (mesh GLB levels) live in object storage, not in the row.

`object_key` names the object; such a row keeps an empty `content`. Rows written before
this, and small previews, keep their bytes inline as before.
"""

import sqlalchemy as sa

from alembic import op

revision = "0059_preview_objects"
down_revision = "0058_place_keys_grants_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scene_previews", sa.Column("object_key", sa.Text()))
    op.add_column("scene_previews", sa.Column("size_bytes", sa.BigInteger()))


def downgrade() -> None:
    op.drop_column("scene_previews", "size_bytes")
    op.drop_column("scene_previews", "object_key")
