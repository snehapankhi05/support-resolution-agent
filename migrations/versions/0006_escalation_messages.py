"""Customer-visible specialist replies on escalated tickets.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "escalation_messages",
        sa.Column(
            "id",
            pg.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("ticket_id", pg.UUID(as_uuid=True), sa.ForeignKey("tickets.id"), nullable=False),
        sa.Column(
            "author_staff_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("staff_users.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("idempotency_key", sa.Text, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "kind IN ('specialist_reply', 'resolution_note')",
            name="ck_escalation_message_kind",
        ),
        sa.CheckConstraint(
            "char_length(btrim(body)) BETWEEN 1 AND 2000",
            name="ck_escalation_message_body",
        ),
        sa.UniqueConstraint(
            "ticket_id", "idempotency_key", name="uq_escalation_message_idempotency"
        ),
    )
    op.create_index(
        "ix_escalation_messages_ticket_id", "escalation_messages", ["ticket_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_escalation_messages_ticket_id", table_name="escalation_messages")
    op.drop_table("escalation_messages")
