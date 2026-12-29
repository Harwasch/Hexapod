"""The account that holds a visitor's scan until they sign up or it expires."""

from alembic import op

revision = "0068_guest_account"
down_revision = "0067_alert_spend"
branch_labels = None
depends_on = None

GUEST = "00000000-0000-0000-0000-00000000f002"


def upgrade() -> None:
    op.execute(
        f"INSERT INTO accounts (id, created_at) VALUES ('{GUEST}', now()) ON CONFLICT DO NOTHING"  # noqa: S608
    )


def downgrade() -> None:
    # Keeps the row while a guest place still hangs on it (scenes.owner_id is RESTRICT).
    op.execute(
        f"DELETE FROM accounts WHERE id = '{GUEST}'"  # noqa: S608
        f" AND NOT EXISTS (SELECT 1 FROM scenes WHERE owner_id = '{GUEST}')"
        f" AND NOT EXISTS (SELECT 1 FROM captures WHERE owner_id = '{GUEST}')"
    )
