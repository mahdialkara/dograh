"""remove billing and number-rental storage

Credits, quotas and per-second pricing were kept on the organization, a usage
cycle table tracked them per period, and rented phone numbers had an open
rental marker with a partial index. Billing and Dograh-managed number rentals
are gone from the application, so their storage goes too.

Revision ID: a7c3e1f9b2d4
Revises: c143b2e4a81f
Create Date: 2026-12-30 15:40:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c3e1f9b2d4"
down_revision: Union[str, None] = "c143b2e4a81f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ORGANIZATION_BILLING_COLUMNS = (
    "quota_type",
    "quota_dograh_tokens",
    "quota_reset_day",
    "quota_start_date",
    "quota_enabled",
    "price_per_second_usd",
)

OPEN_NUMBER_RENTALS = """
    COALESCE((replace(extra_metadata::text, '\\u0000', '\\ufffd')::json #>> '{provider,rental,rental_id}'),
             (replace(extra_metadata::text, '\\u0000', '\\ufffd')::json #>> '{provider,rental,idempotency_key}')) IS NOT NULL
    AND COALESCE((replace(extra_metadata::text, '\\u0000', '\\ufffd')::json #>> '{provider,rental,status}'), '') NOT IN ('released', 'failed')
"""


def upgrade() -> None:
    op.drop_index(
        "idx_phone_numbers_open_rentals", table_name="telephony_phone_numbers"
    )
    op.drop_table("organization_usage_cycles")
    for column in ORGANIZATION_BILLING_COLUMNS:
        op.drop_column("organizations", column)
    # The enum type has no dependent column once quota_type is gone.
    op.execute("DROP TYPE IF EXISTS quota_type")


def downgrade() -> None:
    sa.Enum("monthly", "annual", name="quota_type").create(op.get_bind(), checkfirst=True)
    op.add_column(
        "organizations",
        sa.Column(
            "quota_type",
            sa.Enum("monthly", "annual", name="quota_type"),
            nullable=False,
            server_default=sa.text("'monthly'::quota_type"),
        ),
    )
    op.add_column(
        "organizations",
        sa.Column(
            "quota_dograh_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
    )
    op.add_column(
        "organizations",
        sa.Column(
            "quota_reset_day", sa.Integer(), nullable=False, server_default=sa.text("1")
        ),
    )
    op.add_column(
        "organizations", sa.Column("quota_start_date", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "organizations",
        sa.Column(
            "quota_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    op.add_column("organizations", sa.Column("price_per_second_usd", sa.Float(), nullable=True))
    op.create_table(
        "organization_usage_cycles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quota_dograh_tokens", sa.Integer(), nullable=False),
        sa.Column("used_dograh_tokens", sa.Float(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "total_duration_seconds", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("used_amount_usd", sa.Float(), nullable=True),
        sa.Column("quota_amount_usd", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "period_start", "period_end", name="unique_org_period"
        ),
    )
    op.create_index(
        "idx_usage_cycles_org_period", "organization_usage_cycles", ["organization_id", "period_end"]
    )
    op.create_index(
        "idx_phone_numbers_open_rentals",
        "telephony_phone_numbers",
        ["telephony_configuration_id", "organization_id"],
        postgresql_where=sa.text(OPEN_NUMBER_RENTALS),
    )
