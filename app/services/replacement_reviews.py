"""Specialist review of one photographed damage report.

The staff id comes from the authenticated token. This module does not refund,
ship a replacement, or extend either damage deadline.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from app.db.models import (
    AuditEvent,
    ReplacementDecision,
    ReplacementPhotograph,
    ReplacementReport,
    ReplacementRequest,
    Ticket,
)
from app.services.messages import (
    replacement_approved_message,
    replacement_more_evidence_message,
    replacement_rejected_message,
    replacement_review_started_message,
)
from app.services.replacements import PHOTO_GRACE, photo_is_in_time

OPEN_REVIEW = frozenset({"ready_for_review", "more_evidence"})
TERMINAL = frozenset({"approved", "rejected"})
READABLE = OPEN_REVIEW | TERMINAL
DECISIONS = frozenset({"more_evidence", "approved", "rejected"})

_IDEMPOTENCY = "uq_replacement_decision_idempotency"
_TERMINAL_INDEX = "uq_one_terminal_replacement_decision"
_REQUEST_CONSTRAINT = "uq_replacement_request_report"


@dataclass
class ReviewSnapshot:
    """One report prepared for a reviewer. Photograph bytes are not included."""

    report: ReplacementReport
    ticket: Ticket
    photographs: list[ReplacementPhotograph]
    notes: list[ReplacementDecision]
    replacement_status: str | None
    created: bool = False


def sync_ready_reviews(session: Session, tickets: list[Ticket] | None) -> bool:
    """Mark photographed reports whose 24-hour window has ended.

    ``tickets`` limits the scan to those customers. ``None`` scans every report
    still waiting for photographs, which is the reviewer queue. This does not
    approve a replacement or write a refund.
    """
    now = datetime.now(UTC)
    if tickets is None:
        reports = list(
            session.scalars(
                select(ReplacementReport).where(ReplacementReport.status == "awaiting_photos")
            ).all()
        )
    else:
        order_ids = [ticket.order_id for ticket in tickets if ticket.order_id is not None]
        if not order_ids:
            return False
        reports = list(
            session.scalars(
                select(ReplacementReport).where(
                    ReplacementReport.order_id.in_(order_ids),
                    ReplacementReport.status == "awaiting_photos",
                )
            ).all()
        )
    changed = False
    for report in reports:
        locked = session.scalar(
            select(ReplacementReport)
            .where(ReplacementReport.id == report.id)
            .with_for_update()
        )
        if locked is not None and _promote_if_ready(session, locked, now):
            changed = True
    return changed


def customer_review_state(
    session: Session, tickets: list[Ticket]
) -> dict[uuid.UUID, tuple[bool, list[ReplacementDecision]]]:
    """Return whether review is open, and the specialist notes, for these tickets.

    Notes do not include the staff id. A ticket with no report is closed.
    """
    result: dict[uuid.UUID, tuple[bool, list[ReplacementDecision]]] = {
        ticket.id: (False, []) for ticket in tickets
    }
    order_ids = [ticket.order_id for ticket in tickets if ticket.order_id is not None]
    if not order_ids:
        return result
    reports = list(
        session.scalars(
            select(ReplacementReport).where(ReplacementReport.order_id.in_(order_ids))
        ).all()
    )
    by_order = {report.order_id: report for report in reports}
    report_ids: list[uuid.UUID] = []
    for ticket in tickets:
        if ticket.order_id is None:
            continue
        report = by_order.get(ticket.order_id)
        if report is None or report.ticket_id != ticket.id:
            continue
        report_ids.append(report.id)
    grouped: dict[uuid.UUID, list[ReplacementDecision]] = {report_id: [] for report_id in report_ids}
    if report_ids:
        for note in session.scalars(
            select(ReplacementDecision)
            .where(ReplacementDecision.report_id.in_(report_ids))
            .order_by(ReplacementDecision.created_at, ReplacementDecision.id)
        ).all():
            grouped.setdefault(note.report_id, []).append(note)
    for ticket in tickets:
        if ticket.order_id is None:
            continue
        report = by_order.get(ticket.order_id)
        if report is None or report.ticket_id != ticket.id:
            continue
        result[ticket.id] = (report.status in OPEN_REVIEW, grouped.get(report.id, []))
    return result


def prepare_review(session: Session, report_id: uuid.UUID) -> ReviewSnapshot | None:
    """Lock one report and promote it when the photograph window has ended.

    A report that is still collecting photographs, expired, or ineligible is
    missing. This read does not approve a replacement or write a refund.
    """
    report = session.scalar(
        select(ReplacementReport).where(ReplacementReport.id == report_id).with_for_update()
    )
    if report is None:
        return None
    _promote_if_ready(session, report, datetime.now(UTC))
    if report.status not in READABLE:
        return None
    return _snapshot(session, report, created=False)


def open_reviews(session: Session) -> list[ReviewSnapshot]:
    """Return reports a specialist can still decide. Terminal reports stay off the list."""
    reports = list(
        session.scalars(
            select(ReplacementReport)
            .where(ReplacementReport.status.in_(OPEN_REVIEW))
            .order_by(ReplacementReport.reported_at, ReplacementReport.id)
        ).all()
    )
    return [_snapshot(session, report, created=False) for report in reports]


def record_decision(
    session: Session,
    report_id: uuid.UUID,
    *,
    staff_id: uuid.UUID,
    decision: str,
    note: str,
    idempotency_key: str,
) -> ReviewSnapshot:
    """Store one specialist decision for a report whose photograph window has ended.

    ``staff_id`` is the authenticated reviewer. The same key returns the stored
    decision. This does not create a refund, a proposal, or a shipment.
    """
    if decision not in DECISIONS:
        raise HTTPException(status_code=422, detail="decision is not accepted")
    report = session.scalar(
        select(ReplacementReport).where(ReplacementReport.id == report_id).with_for_update()
    )
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    now = datetime.now(UTC)
    _promote_if_ready(session, report, now)
    existing = _by_key(session, report.id, idempotency_key)
    if existing is not None:
        if existing.decision != decision or existing.note != note:
            raise HTTPException(
                status_code=409, detail="idempotency key reused with a different decision"
            )
        return _snapshot(session, report, created=False)
    if report.status not in OPEN_REVIEW:
        if report.status in TERMINAL:
            raise HTTPException(status_code=409, detail="this report already has a decision")
        raise HTTPException(status_code=404, detail="report not found")
    ticket = session.get(Ticket, report.ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="report not found")
    row = ReplacementDecision(
        report_id=report.id,
        author_staff_id=staff_id,
        decision=decision,
        note=note,
        idempotency_key=idempotency_key,
        created_at=now,
    )
    session.add(row)
    session.flush()
    if decision == "approved":
        report.status = "approved"
        ticket.status = "resolved"
        ticket.resolution_message = replacement_approved_message()
        session.add(
            ReplacementRequest(
                report_id=report.id,
                requested_by=staff_id,
                status="requested",
                created_at=now,
            )
        )
    elif decision == "rejected":
        report.status = "rejected"
        ticket.status = "resolved"
        ticket.resolution_message = replacement_rejected_message()
    else:
        report.status = "more_evidence"
        ticket.resolution_message = replacement_more_evidence_message()
    ticket.updated_at = now
    session.add(
        AuditEvent(
            run_id=None,
            actor=f"staff:{staff_id}",
            event_type=f"replacement_{decision}",
            redacted_payload={"report_id": str(report.id), "decision_id": str(row.id)},
        )
    )
    session.flush()
    return _snapshot(session, report, created=True)


def constraint_name(exc: BaseException) -> str | None:
    """Read the Postgres constraint name from an integrity error, when present."""
    return getattr(getattr(getattr(exc, "orig", None), "diag", None), "constraint_name", None)


def idempotency_conflict(name: str | None) -> bool:
    return name == _IDEMPOTENCY


def already_decided_conflict(name: str | None) -> bool:
    return name in {_TERMINAL_INDEX, _REQUEST_CONSTRAINT}


def _promote_if_ready(session: Session, report: ReplacementReport, now: datetime) -> bool:
    if report.status != "awaiting_photos":
        return False
    if photo_is_in_time(report.reported_at, now):
        return False
    if _count(session, report.id) < 1:
        return False
    ticket = session.get(Ticket, report.ticket_id)
    if ticket is None or ticket.status != "awaiting_customer":
        return False
    report.status = "ready_for_review"
    ticket.resolution_message = replacement_review_started_message()
    ticket.updated_at = now
    return True


def _count(session: Session, report_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(ReplacementPhotograph)
            .where(ReplacementPhotograph.report_id == report_id)
        )
        or 0
    )


def _by_key(session: Session, report_id: uuid.UUID, key: str) -> ReplacementDecision | None:
    return session.scalar(
        select(ReplacementDecision).where(
            ReplacementDecision.report_id == report_id,
            ReplacementDecision.idempotency_key == key,
        )
    )


def _snapshot(session: Session, report: ReplacementReport, *, created: bool) -> ReviewSnapshot:
    ticket = session.get(Ticket, report.ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="report not found")
    photographs = list(
        session.scalars(
            select(ReplacementPhotograph)
            .where(ReplacementPhotograph.report_id == report.id)
            .options(defer(ReplacementPhotograph.content))
            .order_by(ReplacementPhotograph.created_at, ReplacementPhotograph.id)
        ).all()
    )
    notes = list(
        session.scalars(
            select(ReplacementDecision)
            .where(ReplacementDecision.report_id == report.id)
            .order_by(ReplacementDecision.created_at, ReplacementDecision.id)
        ).all()
    )
    replacement_status = session.scalar(
        select(ReplacementRequest.status).where(ReplacementRequest.report_id == report.id)
    )
    return ReviewSnapshot(
        report=report,
        ticket=ticket,
        photographs=photographs,
        notes=notes,
        replacement_status=replacement_status,
        created=created,
    )


def deadline_for(report: ReplacementReport) -> datetime:
    return report.reported_at + PHOTO_GRACE
