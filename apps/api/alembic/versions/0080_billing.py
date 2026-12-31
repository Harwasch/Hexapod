"""Keep provider state separate from the rollback plan. Audit receipts double as deduplication."""

from alembic import op

revision = "0080_billing"
down_revision = "0077_organizations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE accounts ADD billing_state jsonb NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE deletion_receipts ADD pending_storage jsonb")
    for mode in ("test", "live"):
        op.execute(f"""CREATE UNIQUE INDEX billing_customer_{mode}
            ON accounts ((billing_state -> '{mode}' ->> 'customer'))""")
    op.execute("""CREATE UNIQUE INDEX billing_receipt ON audit_events(target_id)
        WHERE action='billing.webhook'""")


def downgrade() -> None:
    op.execute("ALTER TABLE deletion_receipts DROP COLUMN pending_storage")
    op.execute("DROP INDEX IF EXISTS billing_receipt")
    op.execute("ALTER TABLE accounts DROP COLUMN billing_state")
