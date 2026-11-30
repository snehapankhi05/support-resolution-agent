"""Warehouse fulfillment for an approved replacement. Not a refund.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

_KEY = (
    "idempotency_key ~ "
    "'^replacement-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
)


def upgrade() -> None:
    op.create_table(
        "replacement_fulfillments",
        sa.Column(
            "id",
            pg.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "request_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("replacement_requests.id"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("provider_reference", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'dispatched', 'failed', 'unknown')",
            name="ck_replacement_fulfillment_status",
        ),
        sa.CheckConstraint(_KEY, name="ck_replacement_fulfillment_key"),
        sa.CheckConstraint(
            "provider_reference IS NULL OR char_length(provider_reference) > 0",
            name="ck_replacement_fulfillment_reference",
        ),
        sa.UniqueConstraint("request_id", name="uq_replacement_fulfillment_request"),
        sa.UniqueConstraint("idempotency_key", name="uq_replacement_fulfillment_key"),
    )


def downgrade() -> None:
    op.drop_table("replacement_fulfillments")
