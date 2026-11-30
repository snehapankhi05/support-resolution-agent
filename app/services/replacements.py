"""Damage-report window. This module does not create a refund or call a provider."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Order, ReplacementReport, Ticket, WorkflowRun
from app.db.session import SessionLocal
from app.services.messages import (
    damage_not_delivered_message,
    damage_photograph_missed_message,
    damage_report_exists_message,
    damage_report_recorded_message,
    damage_window_closed_message,
    replacement_approved_message,
    replacement_more_evidence_message,
    replacement_rejected_message,
    replacement_review_started_message,
)

REPORT_WINDOW = timedelta(days=7)
PHOTO_GRACE = timedelta(hours=24)
_ORDER_CONFLICT = "uq_replacement_report_order"


def report_is_eligible(delivered_at: datetime | None, reported_at: datetime) -> bool:
    """True when the stored report time is not later than delivery plus 7 days.

    The endpoint is included, matching the refund window's ``>`` comparison.
    A missing delivery time is not eligible. The caller supplies both timestamps.
    """
    if delivered_at is None:
        return False
    return _aware(reported_at) <= _aware(delivered_at) + REPORT_WINDOW


def photo_is_in_time(reported_at: datetime, uploaded_at: datetime) -> bool:
    """True when the upload is not later than 24 hours after the recorded report.

    Uploading does not move ``reported_at``. The endpoint is included.
    """
    return _aware(uploaded_at) <= _aware(reported_at) + PHOTO_GRACE


def apply_damage_report(ticket_id: uuid.UUID, run_id: uuid.UUID) -> str:
    """Record one damage report from the ticket's stored time, or refuse it.

    The report time is ``tickets.created_at``, not the clock at worker time.
    A second report for the same order does not change the first timestamp.
    This function does not write a proposal, an approval, or a refund.
    """
    try:
        with SessionLocal.begin() as session:
            return _apply(session, ticket_id, run_id)
    except IntegrityError as exc:
        if not _order_conflict(exc):
            raise
        with SessionLocal.begin() as session:
            return _close_duplicate(session, ticket_id, run_id)


def _apply(session: Session, ticket_id: uuid.UUID, run_id: uuid.UUID) -> str:
    ticket = session.get(Ticket, ticket_id)
    run = session.get(WorkflowRun, run_id)
    if (
        ticket is None
        or ticket.order_id is None
        or run is None
        or run.ticket_id != ticket.id
        or run.status != "running"
    ):
        return "This request could not be completed."
    order = session.scalar(
        select(Order).where(Order.id == ticket.order_id).with_for_update()
    )
    if order is None or order.customer_id != ticket.customer_id:
        _finish(session, ticket, run, "This request could not be completed.", "resolved")
        return "This request could not be completed."
    existing = session.scalar(
        select(ReplacementReport)
        .where(ReplacementReport.order_id == order.id)
        .with_for_update()
    )
    if existing is not None:
        if existing.ticket_id == ticket.id:
            _complete_run(run)
            return _sentence_for(existing.status)
        return _close_duplicate_in_session(session, ticket, run)
    if order.status != "delivered" or order.delivered_at is None:
        sentence = damage_not_delivered_message()
        _finish(session, ticket, run, sentence, "resolved")
        return sentence
    reported_at = _aware(ticket.created_at)
    if not report_is_eligible(order.delivered_at, reported_at):
        session.add(
            ReplacementReport(
                ticket_id=ticket.id,
                order_id=order.id,
                reported_at=reported_at,
                status="ineligible",
            )
        )
        sentence = damage_window_closed_message()
        _finish(session, ticket, run, sentence, "resolved")
        return sentence
    session.add(
        ReplacementReport(
            ticket_id=ticket.id,
            order_id=order.id,
            reported_at=reported_at,
            status="awaiting_photos",
        )
    )
    sentence = damage_report_recorded_message()
    _finish(session, ticket, run, sentence, "awaiting_customer")
    return sentence


def _close_duplicate(session: Session, ticket_id: uuid.UUID, run_id: uuid.UUID) -> str:
    ticket = session.get(Ticket, ticket_id)
    run = session.get(WorkflowRun, run_id)
    if ticket is None or run is None or run.ticket_id != ticket.id:
        return "This request could not be completed."
    return _close_duplicate_in_session(session, ticket, run)


def _close_duplicate_in_session(session: Session, ticket: Ticket, run: WorkflowRun) -> str:
    sentence = damage_report_exists_message()
    _finish(session, ticket, run, sentence, "resolved")
    return sentence


def _complete_run(run: WorkflowRun) -> None:
    """Finish a repeated run for a ticket that already has a report.

    The stored report time, ticket status, and customer sentence stay as they are.
    """
    if run.status == "running":
        run.status = "completed"
        run.completed_at = datetime.now(UTC)


def _finish(session: Session, ticket: Ticket, run: WorkflowRun, sentence: str, status: str) -> None:
    now = datetime.now(UTC)
    ticket.status = status
    ticket.resolution_message = sentence
    ticket.updated_at = now
    if run.status == "running":
        run.status = "completed"
        run.completed_at = now


def _sentence_for(status: str) -> str:
    if status == "awaiting_photos":
        return damage_report_recorded_message()
    if status == "ineligible":
        return damage_window_closed_message()
    if status == "expired":
        return damage_photograph_missed_message()
    if status == "ready_for_review":
        return replacement_review_started_message()
    if status == "more_evidence":
        return replacement_more_evidence_message()
    if status == "approved":
        return replacement_approved_message()
    if status == "rejected":
        return replacement_rejected_message()
    return "This request could not be completed."


def _order_conflict(exc: IntegrityError) -> bool:
    name = getattr(getattr(getattr(exc, "orig", None), "diag", None), "constraint_name", None)
    return name == _ORDER_CONFLICT


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value
