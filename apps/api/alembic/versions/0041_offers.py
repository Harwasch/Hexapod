"""Durable offer reservations and anonymous referral views.

Revision ID: 0041
Revises: 0040
"""

import sqlalchemy as sa

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def attribution_columns():
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("offer_slug", sa.String(24), nullable=False),
        sa.Column("ref", sa.String(80), nullable=True),
        sa.Column("price_version", sa.String(50), nullable=False),
    ]


def upgrade():
    op.create_table("offer_views", *attribution_columns())
    op.create_table(
        "offer_reservations",
        *attribution_columns(),
        sa.Column("view_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("organisation", sa.String(200), nullable=False),
        sa.Column("role", sa.String(100), nullable=False),
        sa.Column("site_location", sa.String(200), nullable=False),
        sa.Column("approx_acres", sa.Float(), nullable=True),
        sa.Column("home_city", sa.String(120), nullable=True),
        sa.Column("timing", sa.String(100), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
    )
    for table in ("offer_views", "offer_reservations"):
        op.create_index(f"ix_{table}_ref_created", table, ["ref", "created_at"])


def downgrade():
    op.drop_table("offer_reservations")
    op.drop_table("offer_views")
