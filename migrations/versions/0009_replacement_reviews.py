"""Specialist review of photographed damage reports. Not a refund or a shipment.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_STATUSES = (
    "status IN ('awaiting_photos', 'ineligible', 'expired', "
    "'ready_for_review', 'more_evidence', 'approved', 'rejected')"
)


def upgrade() -> None:
    op.drop_constraint("ck_replacement_report_status", "replacement_reports", type_="check")
    op.create_check_constraint(
        "ck_replacement_report_status",
        "replacement_reports",
        _STATUSES,
    )
    op.create_table(
        "replacement_requests",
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
        sa.Column(
            "requested_by",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("staff_users.id"),
            nullable=False,
        ),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('requested')", name="ck_replacement_request_status"),
        sa.UniqueConstraint("report_id", name="uq_replacement_request_report"),
    )
    op.create_table(
        "replacement_decisions",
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
        sa.Column(
            "author_staff_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("staff_users.id"),
            nullable=False,
        ),
        sa.Column("decision", sa.Text, nullable=False),
        sa.Column("note", sa.Text, nullable=False),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('more_evidence', 'approved', 'rejected')",
            name="ck_replacement_decision_kind",
        ),
        sa.CheckConstraint(
            "char_length(btrim(note)) BETWEEN 1 AND 2000",
            name="ck_replacement_decision_note",
        ),
        sa.UniqueConstraint(
            "report_id", "idempotency_key", name="uq_replacement_decision_idempotency"
        ),
    )
    op.create_index(
        "uq_one_terminal_replacement_decision",
        "replacement_decisions",
        ["report_id"],
        unique=True,
        postgresql_where=sa.text("decision IN ('approved', 'rejected')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_one_terminal_replacement_decision", table_name="replacement_decisions"
    )
    op.drop_table("replacement_decisions")
    op.drop_table("replacement_requests")
    op.drop_constraint("ck_replacement_report_status", "replacement_reports", type_="check")
    op.create_check_constraint(
        "ck_replacement_report_status",
        "replacement_reports",
        "status IN ('awaiting_photos', 'ineligible', 'expired')",
    )
