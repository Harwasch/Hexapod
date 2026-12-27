"""Large scene previews (mesh GLB levels) live in object storage, not in the row.

`object_key` names the object; such a row keeps an empty `content`. Rows written before
this, and small previews, keep their bytes inline as before.

down_revision is the head this branch was cut from; rebase it onto the newest head
(0056 mesh reuse, 0057-0058 scan ownership) before merging.
"""

import sqlalchemy as sa

from alembic import op

revision = "0059_preview_objects"
down_revision = "0055_upload_progress"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scene_previews", sa.Column("object_key", sa.Text()))
    op.add_column("scene_previews", sa.Column("size_bytes", sa.BigInteger()))


def downgrade() -> None:
    op.drop_column("scene_previews", "size_bytes")
    op.drop_column("scene_previews", "object_key")
