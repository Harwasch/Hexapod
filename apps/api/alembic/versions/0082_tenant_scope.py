"""Bind an authorized handler to a transaction. Operator installs policies separately."""

from alembic import op

revision = "0082_tenant_scope"
down_revision = "0077_organizations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION public.teloverse_scope(tenant uuid, place uuid)
        RETURNS void LANGUAGE plpgsql SECURITY INVOKER AS $$
        BEGIN
            IF tenant IS NULL THEN RAISE EXCEPTION 'Tenant required'; END IF;
            PERFORM pg_catalog.set_config('role','teloverse_tenant',true);
            IF NOT pg_catalog.row_security_active('public.scenes'::regclass) THEN
                RAISE EXCEPTION 'Tenant policies required';
            END IF;
            PERFORM pg_catalog.set_config('teloverse.tenant',tenant::text,true);
            PERFORM pg_catalog.set_config('teloverse.place',coalesce(place::text,''),true);
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.teloverse_scope(uuid,uuid)")
