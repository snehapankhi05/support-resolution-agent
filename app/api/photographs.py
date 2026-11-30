"""Customer photograph upload. The customer id comes from the token."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, get_db, require_customer
from app.db.models import Ticket
from app.schemas.customer import PhotographSummary
from app.services.damage_photographs import (
    accept_photograph,
    load_photograph,
    read_capped,
)

router = APIRouter()

_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


def _own_ticket(db: Session, customer_id: UUID, ticket_id: UUID) -> Ticket:
    ticket = db.scalar(
        select(Ticket).where(Ticket.id == ticket_id, Ticket.customer_id == customer_id)
    )
    if ticket is None:
        raise HTTPException(status_code=404, detail="ticket not found")
    return ticket


def _summary(photograph) -> PhotographSummary:
    return PhotographSummary(
        id=photograph.id,
        content_type=photograph.content_type,
        byte_size=photograph.byte_size,
        created_at=photograph.created_at,
    )


@router.post("/tickets/{ticket_id}/photographs", response_model=PhotographSummary)
def upload_photograph(
    ticket_id: UUID,
    response: Response,
    file: UploadFile = File(),  # noqa: B008
    customer: Principal = Depends(require_customer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PhotographSummary:
    """Store one photograph for the caller's damage report.

    The customer id is the token's database row. A late or invalid file does not
    create a photograph row and does not move the report time.
    """
    ticket = _own_ticket(db, customer.id, ticket_id)
    content = read_capped(file.file)
    outcome = accept_photograph(db, ticket, content, customer_id=customer.id)
    if outcome.persist:
        db.commit()
    if outcome.photograph is None:
        raise HTTPException(status_code=outcome.status_code, detail=outcome.detail)
    response.status_code = 201 if outcome.created else 200
    return _summary(outcome.photograph)


@router.get("/tickets/{ticket_id}/photographs/{photograph_id}")
def read_photograph(
    ticket_id: UUID,
    photograph_id: UUID,
    customer: Principal = Depends(require_customer),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> Response:
    """Return one photograph owned by the caller. Another customer's file is a 404.

    The token identifies the customer. The response is the stored bytes, not a refund.
    """
    ticket = _own_ticket(db, customer.id, ticket_id)
    photograph = load_photograph(db, ticket, photograph_id, customer_id=customer.id)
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
