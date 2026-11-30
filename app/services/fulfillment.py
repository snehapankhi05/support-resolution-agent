"""Send one approved replacement to the warehouse.

The replacement request stays ``requested``. This module does not refund, and it
does not describe a shipment until the warehouse confirms a dispatch.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    AuditEvent,
    ReplacementFulfillment,
    ReplacementReport,
    ReplacementRequest,
    Ticket,
)
from app.services.messages import (
    replacement_dispatched_message,
    replacement_fulfillment_failed_message,
    replacement_fulfillment_unknown_message,
    replacement_warehouse_accepted_message,
)
from app.services.warehouse import (
    WarehousePayloadConflict,
    WarehouseProvider,
    WarehouseRecord,
    WarehouseUnavailable,
)

OPEN_FULFILLMENT = frozenset({"pending", "accepted", "unknown"})
_TERMINAL_KEEP = frozenset({"dispatched", "failed"})


@dataclass(frozen=True)
class _Attempt:
    id: uuid.UUID
    request_id: uuid.UUID
    idempotency_key: str
    status: str


def fulfillment_idempotency_key(request_id: uuid.UUID) -> str:
    """Stable key for one replacement request. Retries reuse it."""
    return f"replacement-{request_id}"


def advance_fulfillment(
    sessions: sessionmaker[Session], request_id: uuid.UUID, provider: WarehouseProvider
) -> str:
    """Look up the stable key, then post only a pending attempt the warehouse does not have.

    The database transaction commits before the network call. ``unknown`` is never
    posted again. This does not create a refund.
    """
    engine = sessions.kw["bind"]
    key1, key2 = _lock_keys(request_id)
    connection = engine.connect()
    try:
        with connection.begin():
            acquired = connection.execute(
                text("SELECT pg_try_advisory_lock(:k1, :k2)"), {"k1": key1, "k2": key2}
            ).scalar_one()
        if not acquired:
            return "busy"
        attempt = _ensure_pending(sessions, request_id)
        if attempt is None:
            return "missing"
        if attempt.status in _TERMINAL_KEEP:
            return attempt.status
        try:
            found = provider.lookup(idempotency_key=attempt.idempotency_key)
        except WarehouseUnavailable:
            return attempt.status
        if found is not None:
            return _apply(sessions, attempt.id, found)
        if attempt.status != "pending":
            return attempt.status
        try:
            created = provider.create(
                idempotency_key=attempt.idempotency_key, request_id=str(request_id)
            )
        except WarehousePayloadConflict:
            _audit_detached(sessions, attempt, "fulfillment_payload_conflict", None)
            return "conflict"
        except WarehouseUnavailable as exc:
            if exc.ambiguous:
                return _mark_unknown(sessions, attempt.id)
            return "pending"
        return _apply(sessions, attempt.id, created)
    finally:
        with connection.begin():
            connection.execute(
                text("SELECT pg_advisory_unlock(:k1, :k2)"), {"k1": key1, "k2": key2}
            )
        connection.close()


def open_fulfillment_request_ids(sessions: sessionmaker[Session]) -> list[uuid.UUID]:
    """Request ids that still need a lookup or a first send. This does not call the warehouse."""
    with sessions() as session:
        rows = session.scalars(
            select(ReplacementRequest.id)
            .outerjoin(
                ReplacementFulfillment,
                ReplacementFulfillment.request_id == ReplacementRequest.id,
            )
            .where(
                or_(
                    ReplacementFulfillment.id.is_(None),
                    ReplacementFulfillment.status.in_(tuple(OPEN_FULFILLMENT)),
                )
            )
            .order_by(ReplacementRequest.created_at)
        ).all()
    return list(rows)


def customer_fulfillment_open(session: Session, ticket_ids: list[uuid.UUID]) -> dict[uuid.UUID, bool]:
    """True while an approved replacement has not reached a confirmed end state."""
    result = {ticket_id: False for ticket_id in ticket_ids}
    if not ticket_ids:
        return result
    rows = session.execute(
        select(ReplacementReport.ticket_id, ReplacementFulfillment.status)
        .join(ReplacementRequest, ReplacementRequest.report_id == ReplacementReport.id)
        .outerjoin(
            ReplacementFulfillment,
            ReplacementFulfillment.request_id == ReplacementRequest.id,
        )
        .where(ReplacementReport.ticket_id.in_(ticket_ids))
    ).all()
    for ticket_id, status in rows:
        result[ticket_id] = status is None or status in OPEN_FULFILLMENT
    return result


def fulfillment_for_report(
    session: Session, report_id: uuid.UUID
) -> tuple[str | None, str | None]:
    """Return the warehouse status and provider reference for one report, if any."""
    row = session.scalar(
        select(ReplacementFulfillment)
        .join(ReplacementRequest, ReplacementRequest.id == ReplacementFulfillment.request_id)
        .where(ReplacementRequest.report_id == report_id)
    )
    if row is None:
        return None, None
    return row.status, row.provider_reference


def _snapshot(row: ReplacementFulfillment) -> _Attempt:
    return _Attempt(
        id=row.id,
        request_id=row.request_id,
        idempotency_key=row.idempotency_key,
        status=row.status,
    )


def _ensure_pending(sessions: sessionmaker[Session], request_id: uuid.UUID) -> _Attempt | None:
    now = datetime.now(UTC)
    try:
        with sessions.begin() as session:
            request = session.scalar(
                select(ReplacementRequest)
                .where(ReplacementRequest.id == request_id)
                .with_for_update()
            )
            if request is None or request.status != "requested":
                return None
            existing = session.scalar(
                select(ReplacementFulfillment).where(
                    ReplacementFulfillment.request_id == request.id
                )
            )
            if existing is not None:
                return _snapshot(existing)
            row = ReplacementFulfillment(
                request_id=request.id,
                idempotency_key=fulfillment_idempotency_key(request.id),
                status="pending",
                provider_reference=None,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return _snapshot(row)
    except IntegrityError:
        with sessions.begin() as session:
            existing = session.scalar(
                select(ReplacementFulfillment).where(
                    ReplacementFulfillment.request_id == request_id
                )
            )
            return None if existing is None else _snapshot(existing)


def _apply(sessions: sessionmaker[Session], fulfillment_id: uuid.UUID, record: WarehouseRecord) -> str:
    if record.status not in {"accepted", "dispatched", "failed"}:
        return _mark_unknown(sessions, fulfillment_id)
    with sessions.begin() as session:
        row = session.scalar(
            select(ReplacementFulfillment)
            .where(ReplacementFulfillment.id == fulfillment_id)
            .with_for_update()
        )
        if row is None:
            return "missing"
        if row.status == "dispatched":
            return "dispatched"
        if row.status == "failed" and record.status != "dispatched":
            return "failed"
        if record.request_id != str(row.request_id):
            _add_audit(session, row, "fulfillment_payload_conflict", record.provider_reference)
            return "conflict"
        if row.status == record.status:
            if record.provider_reference and row.provider_reference != record.provider_reference:
                row.provider_reference = record.provider_reference
                row.updated_at = datetime.now(UTC)
            return record.status
        row.status = record.status
        if record.provider_reference:
            row.provider_reference = record.provider_reference
        row.updated_at = datetime.now(UTC)
        _headline(session, row)
        _add_audit(session, row, f"fulfillment_{record.status}", record.provider_reference)
        return record.status


def _mark_unknown(sessions: sessionmaker[Session], fulfillment_id: uuid.UUID) -> str:
    with sessions.begin() as session:
        row = session.scalar(
            select(ReplacementFulfillment)
            .where(ReplacementFulfillment.id == fulfillment_id)
            .with_for_update()
        )
        if row is None:
            return "missing"
        if row.status in _TERMINAL_KEEP or row.status == "accepted":
            return row.status
        row.status = "unknown"
        row.updated_at = datetime.now(UTC)
        _headline(session, row)
        _add_audit(session, row, "fulfillment_unknown", row.provider_reference)
        return "unknown"


def _headline(session: Session, row: ReplacementFulfillment) -> None:
    request = session.get(ReplacementRequest, row.request_id)
    if request is None:
        return
    report = session.get(ReplacementReport, request.report_id)
    if report is None:
        return
    ticket = session.get(Ticket, report.ticket_id)
    if ticket is None:
        return
    sentences = {
        "accepted": replacement_warehouse_accepted_message(),
        "dispatched": replacement_dispatched_message(),
        "failed": replacement_fulfillment_failed_message(),
        "unknown": replacement_fulfillment_unknown_message(),
    }
    sentence = sentences.get(row.status)
    if sentence is None:
        return
    ticket.resolution_message = sentence
    ticket.updated_at = row.updated_at


def _audit_detached(
    sessions: sessionmaker[Session],
    attempt: _Attempt,
    event_type: str,
    reference: str | None,
) -> None:
    payload = {
        "request_id": str(attempt.request_id),
        "fulfillment_id": str(attempt.id),
        "status": attempt.status,
    }
    if reference:
        payload["provider_reference"] = reference
    with sessions.begin() as session:
        session.add(
            AuditEvent(
                run_id=None,
                actor="system",
                event_type=event_type,
                redacted_payload=payload,
            )
        )


def _add_audit(
    session: Session,
    row: ReplacementFulfillment,
    event_type: str,
    reference: str | None,
) -> None:
    payload = {
        "request_id": str(row.request_id),
        "fulfillment_id": str(row.id),
        "status": row.status,
    }
    if reference:
        payload["provider_reference"] = reference
    session.add(
        AuditEvent(
            run_id=None,
            actor="system",
            event_type=event_type,
            redacted_payload=payload,
        )
    )


def _lock_keys(request_id: uuid.UUID) -> tuple[int, int]:
    raw = request_id.bytes
    return int.from_bytes(raw[:4], "big", signed=True), int.from_bytes(raw[4:8], "big", signed=True)
