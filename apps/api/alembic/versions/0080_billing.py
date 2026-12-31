"""Keep provider state separate from the rollback plan. Audit receipts double as deduplication."""

from alembic import op

revision = "0080_billing"
down_revision = "0079_data_rights"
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

    # Both services select the billing mode on their own database connection.
    # Older clients have no such setting and continue to use the base plan.
    op.execute("""
    CREATE OR REPLACE FUNCTION signin_plan(tenant public.accounts) RETURNS text
    LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
      WITH active AS (
        SELECT tenant.billing_state -> current_setting('teloverse.billing', true) AS state
        WHERE current_setting('teloverse.billing', true) IN ('test','live')
      )
      SELECT coalesce((SELECT CASE
        WHEN state->>'status'='Cancelled'
          OR (state->>'cancel_at')::numeric <= extract(epoch FROM now())
          OR (state->>'status'='Trial' AND coalesce((state->>'trial_end')::numeric,0)+10800
              <= extract(epoch FROM now())) THEN 'default'
        ELSE state->>'plan' END FROM active), tenant.plan)
    $$
    """)


def downgrade() -> None:
    op.execute("""
    CREATE OR REPLACE FUNCTION signin_plan(tenant public.accounts) RETURNS text
    LANGUAGE sql STABLE SET search_path=pg_catalog AS $$ SELECT tenant.plan $$
    """)
    op.execute("ALTER TABLE deletion_receipts DROP COLUMN pending_storage")
    op.execute("DROP INDEX IF EXISTS billing_receipt")
    op.execute("ALTER TABLE accounts DROP COLUMN billing_state")
