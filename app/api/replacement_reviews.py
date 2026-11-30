"""Reviewer decisions for photographed damage reports.

The staff id comes from the token. A decision cannot name a customer, an amount,
or a shipment.
"""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_db, require_reviewer
from app.db.models import AuditEvent, OrderItem, ReplacementPhotograph, ReplacementRequest
from app.schemas.customer import PhotographSummary
from app.services.fulfillment import fulfillment_for_report
from app.services.replacement_reviews import (
    ReviewSnapshot,
    already_decided_conflict,
    constraint_name,
    deadline_for,
    idempotency_conflict,
    open_reviews,
    prepare_review,
    record_decision,
    sync_ready_reviews,
)

router = APIRouter()

_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


class ReviewNoteView(BaseModel):
    """A specialist note the reviewer and the customer may read. No staff id."""

    id: UUID
    decision: str
    note: str
    created_at: datetime


class ReplacementReview(BaseModel):
    """One damage report a reviewer may decide. The summary is untrusted text."""

    report_id: UUID
    ticket_id: UUID
    status: str
    reported_at: datetime
    photograph_deadline: datetime
    product_names: list[str]
    summary: str
    resolution_message: str | None
    photographs: list[PhotographSummary]
    notes: list[ReviewNoteView]
    replacement_status: str | None
    fulfillment_status: str | None = None
    provider_reference: str | None = None


class ReplacementReviewSummary(BaseModel):
    """Queue row. Photograph bytes are not included."""

    report_id: UUID
    ticket_id: UUID
    status: str
    reported_at: datetime
    product_names: list[str]
    summary: str
    resolution_message: str | None
    photograph_count: int


class ReplacementDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(pattern="^(more_evidence|approved|rejected)$")
    note: str = Field(min_length=1, max_length=2000)
    idempotency_key: UUID


def _clean_note(value: str) -> str:
    text = value.strip()
    if text == "" or len(text) > 2000:
        raise HTTPException(status_code=422, detail="note is required")
    return text


def _product_names(db: Session, order_ids: list[UUID]) -> dict[UUID, list[str]]:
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


def _note_view(note) -> ReviewNoteView:
    return ReviewNoteView(
        id=note.id, decision=note.decision, note=note.note, created_at=note.created_at
    )


def _detail(db: Session, snapshot: ReviewSnapshot) -> ReplacementReview:
    order_id = snapshot.ticket.order_id
    names = _product_names(db, [order_id] if order_id is not None else [])
    fulfillment_status, provider_reference = fulfillment_for_report(db, snapshot.report.id)
    return ReplacementReview(
        report_id=snapshot.report.id,
        ticket_id=snapshot.ticket.id,
        status=snapshot.report.status,
        reported_at=snapshot.report.reported_at,
        photograph_deadline=deadline_for(snapshot.report),
        product_names=names.get(order_id, []) if order_id is not None else [],
        summary=snapshot.ticket.summary,
        resolution_message=snapshot.ticket.resolution_message,
        photographs=[
            PhotographSummary(
                id=photograph.id,
                content_type=photograph.content_type,
                byte_size=photograph.byte_size,
                created_at=photograph.created_at,
            )
            for photograph in snapshot.photographs
        ],
        notes=[_note_view(note) for note in snapshot.notes],
        replacement_status=snapshot.replacement_status,
        fulfillment_status=fulfillment_status,
        provider_reference=provider_reference,
    )


def _summary(db: Session, snapshot: ReviewSnapshot) -> ReplacementReviewSummary:
    order_id = snapshot.ticket.order_id
    names = _product_names(db, [order_id] if order_id is not None else [])
    return ReplacementReviewSummary(
        report_id=snapshot.report.id,
        ticket_id=snapshot.ticket.id,
        status=snapshot.report.status,
        reported_at=snapshot.report.reported_at,
        product_names=names.get(order_id, []) if order_id is not None else [],
        summary=snapshot.ticket.summary,
        resolution_message=snapshot.ticket.resolution_message,
        photograph_count=len(snapshot.photographs),
    )


@router.get("/replacement-reviews", response_model=list[ReplacementReviewSummary])
def list_replacement_reviews(
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[ReplacementReviewSummary]:
    """List photographed reports whose 24-hour window has ended.

    The caller is the staff row behind the token. Expired and ineligible reports
    stay off this list. Opening the list does not approve a replacement.
    """
    del reviewer
    if sync_ready_reviews(db, None):
        db.commit()
    return [_summary(db, snapshot) for snapshot in open_reviews(db)]


@router.get("/replacement-reviews/{report_id}", response_model=ReplacementReview)
def get_replacement_review(
    report_id: UUID,
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ReplacementReview:
    """Return one reviewable damage report. The customer summary is not evidence."""
    del reviewer
    snapshot = prepare_review(db, report_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="report not found")
    db.commit()
    return _detail(db, snapshot)


@router.get("/replacement-reviews/{report_id}/photographs/{photograph_id}")
def read_review_photograph(
    report_id: UUID,
    photograph_id: UUID,
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> Response:
    """Return one photograph on a reviewable report.

    The caller is the staff row behind the token. A customer token is rejected
    before the report is loaded. The bytes are not a refund.
    """
    del reviewer
    snapshot = prepare_review(db, report_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="photograph not found")
    db.commit()
    photograph = db.scalar(
        select(ReplacementPhotograph).where(
            ReplacementPhotograph.id == photograph_id,
            ReplacementPhotograph.report_id == snapshot.report.id,
        )
    )
    if photograph is None:
        raise HTTPException(status_code=404, detail="photograph not found")
    extension = _EXTENSIONS.get(photograph.content_type, "img")
    return Response(
        content=photograph.content,
        media_type=photograph.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'inline; filename="{photograph.id}.{extension}"',
        },
    )


@router.post("/replacement-reviews/{report_id}/decision", response_model=ReplacementReview)
def decide_replacement(
    report_id: UUID,
    body: ReplacementDecisionBody,
    response: Response,
    reviewer: Principal = Depends(require_reviewer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ReplacementReview:
    """Record approve, reject, or more evidence for one photographed report.

    The staff id is the token's database row. The same idempotency key returns
    the stored decision and does not create a second replacement request.
    """
    note = _clean_note(body.note)
    try:
        snapshot = record_decision(
            db,
            report_id,
            staff_id=reviewer.id,
            decision=body.decision,
            note=note,
            idempotency_key=str(body.idempotency_key),
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        name = constraint_name(exc)
        if idempotency_conflict(name):
            snapshot = prepare_review(db, report_id)
            if snapshot is None:
                raise HTTPException(status_code=404, detail="report not found") from exc
            matched = next(
                (
                    item
                    for item in snapshot.notes
                    if item.idempotency_key == str(body.idempotency_key)
                ),
                None,
            )
            if matched is None or matched.decision != body.decision or matched.note != note:
                raise HTTPException(
                    status_code=409,
                    detail="idempotency key reused with a different decision",
                ) from exc
            response.status_code = 200
            _enqueue_approved(db, snapshot)
            return _detail(db, snapshot)
        if already_decided_conflict(name):
            raise HTTPException(
                status_code=409, detail="this report already has a decision"
            ) from exc
        raise
    response.status_code = 201 if snapshot.created else 200
    _enqueue_approved(db, snapshot)
    return _detail(db, snapshot)


def _enqueue_approved(db: Session, snapshot: ReviewSnapshot) -> None:
    """Publish the request id after the approval is stored. A broker failure stays an audit."""
    if snapshot.report.status != "approved":
        return
    request_id = db.scalar(
        select(ReplacementRequest.id).where(ReplacementRequest.report_id == snapshot.report.id)
    )
    if request_id is None:
        return
    from app.worker import BROKER_ERRORS, enqueue_fulfillment

    try:
        enqueue_fulfillment(request_id)
    except BROKER_ERRORS:
        db.add(
            AuditEvent(
                run_id=None,
                actor="system",
                event_type="fulfillment_enqueue_failed",
                redacted_payload={"request_id": str(request_id)},
            )
        )
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
