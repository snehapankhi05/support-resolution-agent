"""Customer photographs for one damage report. This module does not refund or approve."""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.db.models import AuditEvent, ReplacementPhotograph, ReplacementReport, Ticket
from app.services.messages import (
    damage_photograph_missed_message,
    damage_photograph_received_message,
    damage_photograph_window_closed_message,
)
from app.services.replacements import PHOTO_GRACE, photo_is_in_time

MAX_PHOTOGRAPHS = 5
MAX_PHOTOGRAPH_BYTES = 5 * 1024 * 1024
_HASH_CONSTRAINT = "uq_replacement_photograph_hash"

NOT_ACCEPTED = "This file is not an accepted photograph. Use a JPEG, PNG, or WebP image."
TOO_LARGE = "This photograph is larger than 5 MB."
TOO_MANY = "This damage report already has the maximum number of photographs."
CANNOT_ADD = "A photograph cannot be added to this case."


@dataclass(frozen=True)
class PhotographOutcome:
    """Result of one upload. ``photograph`` is set only when a stored row is returned."""

    status_code: int
    detail: str
    persist: bool
    created: bool = False
    photograph: ReplacementPhotograph | None = None


def detected_image_type(content: bytes) -> str | None:
    """Return the image type from the file signature. The declared type is not used."""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def read_capped(upload: BinaryIO) -> bytes:
    """Read at most one byte past the size cap. The rest of a larger file is not kept."""
    return upload.read(MAX_PHOTOGRAPH_BYTES + 1)


def sync_expired_photographs(session: Session, tickets: list[Ticket]) -> bool:
    """Close reports whose grace ended with no photograph.

    The ticket list is already limited to the caller. This does not create a
    proposal, a refund, or an escalation.
    """
    now = datetime.now(UTC)
    changed = False
    for ticket in tickets:
        if _expire_if_needed(session, ticket, now):
            changed = True
    return changed


def photograph_state(
    session: Session, ticket: Ticket
) -> tuple[datetime | None, bool, list[ReplacementPhotograph]]:
    """Return the deadline, whether another upload is open, and stored photographs.

    Photograph bytes are not loaded. A report that is not waiting for photographs
    has no open upload.
    """
    if ticket.order_id is None:
        return None, False, []
    report = session.scalar(
        select(ReplacementReport).where(ReplacementReport.order_id == ticket.order_id)
    )
    if report is None or report.ticket_id != ticket.id or report.status == "ineligible":
        return None, False, []
    photographs = list(
        session.scalars(
            select(ReplacementPhotograph)
            .where(ReplacementPhotograph.report_id == report.id)
            .options(defer(ReplacementPhotograph.content))
            .order_by(ReplacementPhotograph.created_at, ReplacementPhotograph.id)
        ).all()
    )
    deadline = report.reported_at + PHOTO_GRACE
    upload_open = report.status == "awaiting_photos" and photo_is_in_time(
        report.reported_at, datetime.now(UTC)
    ) and len(photographs) < MAX_PHOTOGRAPHS
    return deadline, upload_open, photographs


def accept_photograph(
    session: Session, ticket: Ticket, content: bytes, *, customer_id: uuid.UUID
) -> PhotographOutcome:
    """Store one valid photograph or refuse it. The report time does not move.

    ``customer_id`` is the authenticated customer. A ticket owned by someone else
    is refused before any photograph row is written. This does not approve a
    replacement or write a refund.
    """
    if ticket.customer_id != customer_id or ticket.order_id is None:
        return PhotographOutcome(404, "ticket not found", False)
    report = session.scalar(
        select(ReplacementReport)
        .where(ReplacementReport.order_id == ticket.order_id)
        .with_for_update()
    )
    if report is None or report.ticket_id != ticket.id:
        return PhotographOutcome(422, CANNOT_ADD, False)
    now = datetime.now(UTC)
    count = _count(session, report.id)
    if report.status == "expired":
        return PhotographOutcome(422, damage_photograph_missed_message(), False)
    if report.status != "awaiting_photos":
        return PhotographOutcome(422, CANNOT_ADD, False)
    if not photo_is_in_time(report.reported_at, now):
        if count == 0:
            _expire(ticket, report, now)
            return PhotographOutcome(422, damage_photograph_missed_message(), True)
        return PhotographOutcome(422, damage_photograph_window_closed_message(), False)
    image_type = detected_image_type(content)
    if image_type is None or len(content) == 0:
        return PhotographOutcome(422, NOT_ACCEPTED, False)
    if len(content) > MAX_PHOTOGRAPH_BYTES:
        return PhotographOutcome(422, TOO_LARGE, False)
    if count >= MAX_PHOTOGRAPHS:
        return PhotographOutcome(422, TOO_MANY, False)
    digest = hashlib.sha256(content).hexdigest()
    existing = _by_hash(session, report.id, digest)
    if existing is not None:
        return PhotographOutcome(200, "stored", False, photograph=existing)
    photograph = ReplacementPhotograph(
        report_id=report.id,
        sha256=digest,
        content_type=image_type,
        byte_size=len(content),
        content=content,
        created_at=now,
    )
    try:
        with session.begin_nested():
            session.add(photograph)
            session.flush()
    except IntegrityError as exc:
        if not _hash_conflict(exc):
            raise
        existing = _by_hash(session, report.id, digest)
        if existing is None:
            raise
        return PhotographOutcome(200, "stored", False, photograph=existing)
    if ticket.resolution_message != damage_photograph_received_message():
        ticket.resolution_message = damage_photograph_received_message()
        ticket.updated_at = now
    session.add(
        AuditEvent(
            run_id=None,
            actor=f"customer:{customer_id}",
            event_type="damage_photograph_accepted",
            redacted_payload={
                "photograph_id": str(photograph.id),
                "report_id": str(report.id),
                "sha256": digest,
            },
        )
    )
    return PhotographOutcome(201, "stored", True, created=True, photograph=photograph)


def load_photograph(
    session: Session, ticket: Ticket, photograph_id: uuid.UUID, *, customer_id: uuid.UUID
) -> ReplacementPhotograph | None:
    """Return one photograph on the caller's ticket. Another customer's row is missing."""
    if ticket.customer_id != customer_id or ticket.order_id is None:
        return None
    report = session.scalar(
        select(ReplacementReport).where(ReplacementReport.order_id == ticket.order_id)
    )
    if report is None or report.ticket_id != ticket.id:
        return None
    return session.scalar(
        select(ReplacementPhotograph).where(
            ReplacementPhotograph.id == photograph_id,
            ReplacementPhotograph.report_id == report.id,
        )
    )


def _expire_if_needed(session: Session, ticket: Ticket, now: datetime) -> bool:
    if ticket.order_id is None:
        return False
    report = session.scalar(
        select(ReplacementReport)
        .where(ReplacementReport.order_id == ticket.order_id)
        .with_for_update()
    )
    if report is None or report.ticket_id != ticket.id or report.status != "awaiting_photos":
        return False
    if photo_is_in_time(report.reported_at, now) or _count(session, report.id) != 0:
        return False
    _expire(ticket, report, now)
    return True


def _expire(ticket: Ticket, report: ReplacementReport, now: datetime) -> None:
    report.status = "expired"
    ticket.status = "resolved"
    ticket.resolution_message = damage_photograph_missed_message()
    ticket.updated_at = now


def _count(session: Session, report_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(ReplacementPhotograph)
            .where(ReplacementPhotograph.report_id == report_id)
        )
        or 0
    )


def _by_hash(session: Session, report_id: uuid.UUID, digest: str) -> ReplacementPhotograph | None:
    return session.scalar(
        select(ReplacementPhotograph).where(
            ReplacementPhotograph.report_id == report_id,
            ReplacementPhotograph.sha256 == digest,
        )
    )


def _hash_conflict(exc: IntegrityError) -> bool:
    name = getattr(getattr(getattr(exc, "orig", None), "diag", None), "constraint_name", None)
    return name == _HASH_CONSTRAINT
