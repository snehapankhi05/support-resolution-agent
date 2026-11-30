"""Customer order and ticket bodies. Unknown fields are rejected."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MessageKind = Literal["specialist_reply", "resolution_note"]

TicketCategory = Literal["order_status", "refund_request", "damaged_item"]


class OrderResponse(BaseModel):
    id: UUID
    status: str
    currency: str
    paid_amount_minor: int
    refund_committed_minor: int
    delivered_at: datetime | None
    # Catalog names for display. Not used for eligibility or refund amounts.
    product_names: list[str]


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    category: TicketCategory
    summary: str = Field(min_length=1, max_length=2000)


class TicketUpdate(BaseModel):
    """A specialist message the customer may read. The staff id is not included."""

    id: UUID
    kind: MessageKind
    body: str
    created_at: datetime


class ReviewNote(BaseModel):
    """A specialist note on a damage report. The staff id is not included."""

    id: UUID
    decision: Literal["more_evidence", "approved", "rejected"]
    note: str
    created_at: datetime


class PhotographSummary(BaseModel):
    """Metadata for one stored photograph. The bytes are not included."""

    id: UUID
    content_type: str
    byte_size: int
    created_at: datetime


class TicketResponse(BaseModel):
    id: UUID
    order_id: UUID | None
    category: str
    status: str
    summary: str
    refund_status: str | None
    message: str | None
    # Catalog names for the linked order. Display only.
    product_names: list[str]
    # Specialist replies. Empty when nobody has written one. Not a refund outcome.
    updates: list[TicketUpdate] = Field(default_factory=list)
    # Damage-report photograph window. Empty for every other ticket.
    photograph_deadline: datetime | None = None
    photograph_upload_open: bool = False
    photographs: list[PhotographSummary] = Field(default_factory=list)
    # True while a specialist can still decide this damage report.
    replacement_review_open: bool = False
    review_notes: list[ReviewNote] = Field(default_factory=list)
    # True while an approved replacement has not reached a confirmed warehouse end.
    replacement_fulfillment_open: bool = False
