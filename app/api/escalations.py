"""Staff view of escalated tickets, plus a customer-visible reply.

A reply does not create a proposal, an approval, or a refund. The staff id comes
from the token's database row. The request body cannot name a customer, a reviewer,
or an amount.
"""

import uuid
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_db, require_reviewer
from app.db.models import AuditEvent, EscalationMessage, OrderItem, Ticket
from app.schemas.customer import TicketUpdate
from app.services.messages import specialist_reviewed_message

router = APIRouter()

MessageKind = Literal["specialist_reply", "resolution_note"]
_MESSAGE_KINDS = frozenset({"specialist_reply", "resolution_note"})
_IDEMPOTENCY_CONSTRAINT = "uq_escalation_message_idempotency"


class EscalationView(BaseModel):
    """Escalated ticket fields a reviewer may see. Amounts are absent.

    ``summary`` is the customer's own description. It is not refund evidence.
    """

    ticket_id: UUID
    status: str
    category: str
    product_names: list[str]
    resolution_message: str | None
    summary: str
    messages: list[TicketUpdate]


class EscalationReplyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=2000)
    idempotency_key: UUID


class EscalationResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=1, max_length=2000)
    idempotency_key: UUID


def _product_names(db: Session, order_ids: list[UUID]) -> dict[UUID, list[str]]:
    """Catalog names from order_items. Customer text is not a product name."""
    unique = list(dict.fromkeys(order_ids))
    if not unique:
        return {}
    rows = db.execute(
        select(OrderItem.order_id, OrderItem.product_name)
        .where(OrderItem.order_id.in_(unique))
        .order_by(OrderItem.product_name)
    ).all()
    grouped: dict[UUID, list[str]] = {order_id: [] for order_id in unique}
    for order_id, name in rows:
        if isinstance(name, str) and name.strip():
            grouped.setdefault(order_id, []).append(name.strip())
    return grouped


def _messages_by_ticket(db: Session, ticket_ids: list[UUID]) -> dict[UUID, list[TicketUpdate]]:
    """Customer-visible specialist rows. The staff author is not copied."""
    unique = list(dict.fromkeys(ticket_ids))
    grouped: dict[UUID, list[TicketUpdate]] = {ticket_id: [] for ticket_id in unique}
    if not unique:
        return grouped
    rows = db.scalars(
        select(EscalationMessage)
        .where(EscalationMessage.ticket_id.in_(unique))
        .order_by(EscalationMessage.created_at, EscalationMessage.id)
    ).all()
    for row in rows:
        if row.kind not in _MESSAGE_KINDS:
            continue
        grouped.setdefault(row.ticket_id, []).append(
            TicketUpdate(id=row.id, kind=row.kind, body=row.body, created_at=row.created_at)
        )
    return grouped


def _view(ticket: Ticket, product_names: list[str], messages: list[TicketUpdate]) -> EscalationView:
    """Copy stored fields. This does not derive a refund message."""
    return EscalationView(
        ticket_id=ticket.id,
        status=ticket.status,
        category=ticket.category,
        product_names=product_names,
        resolution_message=ticket.resolution_message,
        summary=ticket.summary,
        messages=messages,
    )


def _view_for(db: Session, ticket: Ticket) -> EscalationView:
    names = _product_names(db, [ticket.order_id] if ticket.order_id is not None else [])
    messages = _messages_by_ticket(db, [ticket.id]).get(ticket.id, [])
    return _view(
        ticket,
        names.get(ticket.order_id, []) if ticket.order_id is not None else [],
        messages,
    )


def _readable(db: Session, ticket: Ticket) -> bool:
    """An open escalation, or a specialist case that has already been reviewed."""
    if ticket.status == "escalated":
        return True
    if ticket.status != "resolved":
        return False
    found = db.scalar(
        select(EscalationMessage.id).where(EscalationMessage.ticket_id == ticket.id).limit(1)
    )
    return found is not None


def _clean_text(value: str) -> str:
    text = value.strip()
    if text == "" or len(text) > 2000:
        raise HTTPException(status_code=422, detail="message is required")
    return text


def _idempotency_conflict(exc: IntegrityError) -> bool:
    name = getattr(getattr(getattr(exc, "orig", None), "diag", None), "constraint_name", None)
    return name == _IDEMPOTENCY_CONSTRAINT


def _record_message(
    db: Session,
    reviewer: Principal,
    ticket_id: UUID,
    *,
    kind: MessageKind,
    text: str,
    idempotency_key: UUID,
    resolve: bool,
) -> EscalationView:
    """Lock the ticket, store one visible message, and commit before returning.

    The reviewer id is the staff row behind the token. A repeated key returns the
    stored row. This function does not approve a refund or call the payment provider.
    """
    key = str(idempotency_key)
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if ticket is None:
        raise HTTPException(status_code=404, detail="ticket not found")
    existing = db.scalar(
        select(EscalationMessage).where(
            EscalationMessage.ticket_id == ticket.id,
            EscalationMessage.idempotency_key == key,
        )
    )
    if existing is not None:
        if existing.body != text or existing.kind != kind:
            raise HTTPException(
                status_code=409, detail="idempotency key reused with a different message"
            )
        view = _view_for(db, ticket)
        db.commit()
        return view
    if ticket.status == "resolved":
        detail = (
            "escalation is already resolved"
            if resolve
            else "escalation is no longer open for replies"
        )
        raise HTTPException(status_code=409, detail=detail)
    if ticket.status != "escalated":
        raise HTTPException(status_code=404, detail="ticket not found")
    message = EscalationMessage(
        id=uuid.uuid4(),
        ticket_id=ticket.id,
        author_staff_id=reviewer.id,
        kind=kind,
        body=text,
        idempotency_key=key,
        created_at=datetime.now(UTC),
    )
    db.add(message)
    if resolve:
        ticket.status = "resolved"
        ticket.resolution_message = specialist_reviewed_message()
        ticket.updated_at = datetime.now(UTC)
    db.add(
        AuditEvent(
            run_id=None,
            actor=f"staff:{reviewer.id}",
            event_type="escalation_resolved" if resolve else "escalation_reply",
            redacted_payload={"ticket_id": str(ticket.id), "message_id": str(message.id)},
        )
    )
    db.flush()
    view = _view_for(db, ticket)
    db.commit()
    return view


def _record_or_replay(
    db: Session,
    reviewer: Principal,
    ticket_id: UUID,
    *,
    kind: MessageKind,
    text: str,
    idempotency_key: UUID,
    resolve: bool,
) -> EscalationView:
    try:
        return _record_message(
            db,
            reviewer,
            ticket_id,
            kind=kind,
            text=text,
            idempotency_key=idempotency_key,
            resolve=resolve,
        )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        if not _idempotency_conflict(exc):
            raise
        key = str(idempotency_key)
        existing = db.scalar(
            select(EscalationMessage).where(
                EscalationMessage.ticket_id == ticket_id,
                EscalationMessage.idempotency_key == key,
            )
        )
        if existing is None or existing.body != text or existing.kind != kind:
            raise HTTPException(
                status_code=409, detail="idempotency key reused with a different message"
            ) from exc
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="ticket not found") from exc
        return _view_for(db, ticket)


@router.get("/escalations", response_model=list[EscalationView])
def list_escalations(
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[EscalationView]:
    """List every escalated ticket for a reviewer or admin.

    The caller is the staff row behind the token. The request cannot name a customer
    or widen the status filter. Resolved cases stay off this list.
    """
    del reviewer
    tickets = db.scalars(
        select(Ticket).where(Ticket.status == "escalated").order_by(Ticket.created_at)
    ).all()
    order_ids = [ticket.order_id for ticket in tickets if ticket.order_id is not None]
    names = _product_names(db, order_ids)
    messages = _messages_by_ticket(db, [ticket.id for ticket in tickets])
    return [
        _view(
            ticket,
            names.get(ticket.order_id, []) if ticket.order_id is not None else [],
            messages.get(ticket.id, []),
        )
        for ticket in tickets
    ]


@router.get("/escalations/{ticket_id}", response_model=EscalationView)
def get_escalation(
    ticket_id: UUID,
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> EscalationView:
    """Return one escalated ticket, or a reviewed specialist case.

    A missing id and a ticket that was never a specialist case share one 404.
    This read does not create a proposal or a refund operation.
    """
    del reviewer
    ticket = db.get(Ticket, ticket_id)
    if ticket is None or not _readable(db, ticket):
        raise HTTPException(status_code=404, detail="ticket not found")
    return _view_for(db, ticket)


@router.post("/escalations/{ticket_id}/replies", response_model=EscalationView)
def reply_to_escalation(
    ticket_id: UUID,
    body: EscalationReplyBody,
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> EscalationView:
    """Store one customer-visible reply while the ticket is still escalated.

    The author is the staff row behind the token. The same idempotency key returns
    the stored reply and does not write a second audit row.
    """
    return _record_or_replay(
        db,
        reviewer,
        ticket_id,
        kind="specialist_reply",
        text=_clean_text(body.body),
        idempotency_key=body.idempotency_key,
        resolve=False,
    )


@router.post("/escalations/{ticket_id}/resolve", response_model=EscalationView)
def resolve_escalation(
    ticket_id: UUID,
    body: EscalationResolveBody,
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> EscalationView:
    """Close an escalated ticket with a fixed headline and the reviewer's note.

    The headline is code. The note cannot approve a refund, a replacement, or a
    payment. A second resolve with a new key is rejected.
    """
    return _record_or_replay(
        db,
        reviewer,
        ticket_id,
        kind="resolution_note",
        text=_clean_text(body.note),
        idempotency_key=body.idempotency_key,
        resolve=True,
    )
