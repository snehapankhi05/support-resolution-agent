"""Accepted damage photographs. Not a refund.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_replacement_report_status", "replacement_reports", type_="check")
    op.create_check_constraint(
        "ck_replacement_report_status",
        "replacement_reports",
        "status IN ('awaiting_photos', 'ineligible', 'expired')",
    )
    op.create_table(
        "replacement_photographs",
        sa.Column(
            "id",
            pg.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "report_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("replacement_reports.id"),
            nullable=False,
        ),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("content_type", sa.Text, nullable=False),
        sa.Column("byte_size", sa.Integer, nullable=False),
        sa.Column("content", pg.BYTEA, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name="ck_replacement_photograph_type",
        ),
        sa.CheckConstraint(
            "byte_size > 0 AND byte_size <= 5242880",
            name="ck_replacement_photograph_limit",
        ),
        sa.CheckConstraint(
            "octet_length(content) = byte_size",
            name="ck_replacement_photograph_size",
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_replacement_photograph_sha256"),
        sa.UniqueConstraint("report_id", "sha256", name="uq_replacement_photograph_hash"),
    )


def downgrade() -> None:
    op.drop_table("replacement_photographs")
    op.drop_constraint("ck_replacement_report_status", "replacement_reports", type_="check")
    op.create_check_constraint(
        "ck_replacement_report_status",
        "replacement_reports",
        "status IN ('awaiting_photos', 'ineligible')",
    )
