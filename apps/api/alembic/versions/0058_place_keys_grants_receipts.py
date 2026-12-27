"""Place keys, support grants with an access log, and deletion receipts."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0058_place_keys_grants_receipts"
down_revision = "0057_owners"
branch_labels = None
depends_on = None


def _uuid(name: str, *args: object, **kw: object) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kw)


def _at(name: str, **kw: object) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), **kw)


def upgrade() -> None:
    # The sign-up age check (api/gate.py): null until the customer confirms.
    op.add_column("accounts", _at("age_confirmed_at"))
    op.add_column("accounts", sa.Column("age_minimum", sa.SmallInteger))
    # The daily caps on what a customer can start (services/usage.py).
    op.create_table(
        "usage_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _uuid("owner_id", sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        _at("at", nullable=False),
    )
    op.create_index("usage_events_owner", "usage_events", ["owner_id", "kind", "at"])
    owner = lambda: _uuid(  # noqa: E731
        "owner_id", sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    place = lambda: _uuid(  # noqa: E731
        "scene_id", sa.ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False
    )
    op.create_table(
        "place_keys",
        _uuid("id", primary_key=True),
        owner(),
        place(),
        sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String(32)), nullable=False),
        _at("created_at", nullable=False, server_default=sa.func.now()),
        _at("expires_at", nullable=False),
        _at("revoked_at"),
        _at("last_used_at"),
    )
    op.create_index("ix_place_keys_owner_id", "place_keys", ["owner_id"])
    op.create_index("ix_place_keys_scene_id", "place_keys", ["scene_id"])
    op.create_table(
        "support_grants",
        _uuid("id", primary_key=True),
        owner(),
        place(),
        sa.Column("reason", sa.String(200), nullable=False),
        _at("created_at", nullable=False, server_default=sa.func.now()),
        _at("expires_at", nullable=False),
        _at("revoked_at"),
    )
    op.create_index("support_grants_live", "support_grants", ["scene_id", "expires_at"])
    # No foreign keys: the log outlives the place it names.
    op.create_table(
        "access_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _at("at", nullable=False, server_default=sa.func.now()),
        _uuid("owner_id", nullable=False),
        _uuid("scene_id", nullable=False),
        _uuid("grant_id"),
        sa.Column("credential", sa.String(16), nullable=False),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("path", sa.Text, nullable=False),
    )
    op.create_index("access_log_owner", "access_log", ["owner_id", "at"])
    op.create_table(
        "deletion_receipts",
        _uuid("id", primary_key=True),
        _uuid("owner_id", nullable=False),
        sa.Column("subject", sa.String(16), nullable=False),
        _uuid("subject_id", nullable=False),
        _at("requested_at", nullable=False),
        _at("purged_at", nullable=False, server_default=sa.func.now()),
        sa.Column("counts", postgresql.JSONB, nullable=False, server_default="{}"),
        _at("backups_clear_at", nullable=False),
    )
    op.create_index("ix_deletion_receipts_owner_id", "deletion_receipts", ["owner_id"])
    op.create_index("ix_deletion_receipts_subject_id", "deletion_receipts", ["subject_id"])


def downgrade() -> None:
    for table in (
        "deletion_receipts",
        "access_log",
        "support_grants",
        "place_keys",
        "usage_events",
    ):
        op.drop_table(table)
    op.drop_column("accounts", "age_minimum")
    op.drop_column("accounts", "age_confirmed_at")
