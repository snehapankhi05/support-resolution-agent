"""Insert Asha's damage-demo orders on support_ui.

The open-window order has no ticket. The review order is already 25 hours old
and has one photograph, so a reviewer can open it without waiting a day.
Three more orders are delivered inside the last three days and have no tickets,
so a fresh photograph upload can be tested without filing on the fan or lamp.
Existing orders are not updated. This script does not seed or refund.

Usage: uv run python -m scripts.demo_damage_case
The process DATABASE_URL must name support_ui.
"""

import base64
import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import (
    Customer,
    Order,
    OrderItem,
    ReplacementPhotograph,
    ReplacementReport,
    Ticket,
)
from app.db.session import SessionLocal
from app.services.messages import damage_photograph_received_message

ALLOWED_DATABASE = "support_ui"
OPEN_SKU = "sku-demo-damage-open"
REVIEW_SKU = "sku-demo-damage-review"
# Fresh upload tests. Each order can have only one damage report.
PHOTO_CASES = (
    ("sku-demo-photo-frame", "Demo photo frame", 149900, 1),
    ("sku-demo-photo-album", "Demo photo album", 159900, 2),
    ("sku-demo-photo-light", "Demo photo light", 169900, 3),
)
# 1x1 JPEG. The signature is what the upload path checks; this one also displays.
_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wCEAAkGBxISEhUTEhIVFhUXFxUYFRcVFxUVFRUYHSggGBol"
    "GxUVITEhJSkrLi4uFx8zODMtNygtLisBCgoKDg0OGhAQGy0lHyUtLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLf/AABEIAQABAAMBIgACEQEDEQH/xAAbAAEAAgID"
    "AAAAAAAAAAAAAAACAQMEAAUHBv/EABQBAQAAAAAAAAAAAAAAAAAAAAD/xAAUAQEAAAAAAAAAAAAA"
    "AAAAAAAA/9oADAMBAAIQAxAAAAH1f//EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAQUCf//E"
    "ABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQMBAT8Bf//EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQIB"
    "AT8Bf//EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEABj8Cf//EABQQAQAAAAAAAAAAAAAAAAAAAAD/"
    "2gAIAQEAAT8hf//Z"
)


class DemoDatabaseRefused(RuntimeError):
    """The process is not connected to the demo database."""


def require_demo_database(name: str | None) -> None:
    """Allow a write only when the connected database is support_ui."""
    if name != ALLOWED_DATABASE:
        raise DemoDatabaseRefused(
            f"Refusing database {name!r}. This script writes only {ALLOWED_DATABASE}."
        )


def main() -> None:
    """Insert the demo orders when they are absent. A second run changes nothing."""
    with SessionLocal() as session:
        current = session.execute(text("SELECT current_database()")).scalar_one()
        require_demo_database(current)
        version = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        if version != "0010":
            raise SystemExit(f"support_ui is at Alembic {version}, not 0010. Migrate before inserting.")
        customer = session.scalar(select(Customer).where(Customer.email == "asha@seed.example"))
        if customer is None:
            raise SystemExit("Asha is not on support_ui. This script does not seed customers.")
        open_order = _ensure_open_order(session, customer.id)
        review_order = _ensure_review_case(session, customer.id)
        upload_orders = [
            (sku, _ensure_upload_order(session, customer.id, sku, name, amount, days))
            for sku, name, amount, days in PHOTO_CASES
        ]
        session.commit()
    print(f"database {current}")
    print(f"open order {open_order}")
    print(f"review order {review_order}")
    for sku, order_id in upload_orders:
        print(f"upload order {sku} {order_id}")


def _ensure_open_order(session: Session, customer_id: uuid.UUID) -> uuid.UUID:
    found = _order_for_sku(session, OPEN_SKU)
    if found is not None:
        return found
    now = datetime.now(UTC)
    order = Order(
        customer_id=customer_id,
        status="delivered",
        paid_amount_minor=199900,
        refund_committed_minor=0,
        delivered_at=now - timedelta(days=1),
        created_at=now - timedelta(days=2),
    )
    session.add(order)
    session.flush()
    session.add(
        OrderItem(
            order_id=order.id,
            product_id=OPEN_SKU,
            product_name="Demo desk fan",
            quantity=1,
            paid_amount_minor=199900,
        )
    )
    return order.id


def _ensure_review_case(session: Session, customer_id: uuid.UUID) -> uuid.UUID:
    found = _order_for_sku(session, REVIEW_SKU)
    if found is not None:
        return found
    now = datetime.now(UTC)
    reported_at = now - timedelta(hours=25)
    order = Order(
        customer_id=customer_id,
        status="delivered",
        paid_amount_minor=249900,
        refund_committed_minor=0,
        delivered_at=now - timedelta(days=2),
        created_at=now - timedelta(days=3),
    )
    session.add(order)
    session.flush()
    session.add(
        OrderItem(
            order_id=order.id,
            product_id=REVIEW_SKU,
            product_name="Demo desk lamp",
            quantity=1,
            paid_amount_minor=249900,
        )
    )
    ticket = Ticket(
        customer_id=customer_id,
        order_id=order.id,
        category="damaged_item",
        status="awaiting_customer",
        summary="The demo desk lamp arrived with a cracked base.",
        resolution_message=damage_photograph_received_message(),
        created_at=reported_at,
        updated_at=reported_at,
    )
    session.add(ticket)
    session.flush()
    report = ReplacementReport(
        ticket_id=ticket.id,
        order_id=order.id,
        reported_at=reported_at,
        status="awaiting_photos",
        created_at=reported_at,
    )
    session.add(report)
    session.flush()
    digest = hashlib.sha256(_JPEG).hexdigest()
    session.add(
        ReplacementPhotograph(
            report_id=report.id,
            sha256=digest,
            content_type="image/jpeg",
            byte_size=len(_JPEG),
            content=_JPEG,
            created_at=reported_at + timedelta(hours=1),
        )
    )
    return order.id


def _ensure_upload_order(
    session: Session,
    customer_id: uuid.UUID,
    sku: str,
    product_name: str,
    paid_minor: int,
    delivered_days_ago: int,
) -> uuid.UUID:
    """Insert one delivered order with no ticket. An existing sku is left unchanged."""
    found = _order_for_sku(session, sku)
    if found is not None:
        return found
    now = datetime.now(UTC)
    order = Order(
        customer_id=customer_id,
        status="delivered",
        paid_amount_minor=paid_minor,
        refund_committed_minor=0,
        delivered_at=now - timedelta(days=delivered_days_ago),
        created_at=now - timedelta(days=delivered_days_ago + 1),
    )
    session.add(order)
    session.flush()
    session.add(
        OrderItem(
            order_id=order.id,
            product_id=sku,
            product_name=product_name,
            quantity=1,
            paid_amount_minor=paid_minor,
        )
    )
    return order.id


def _order_for_sku(session: Session, sku: str) -> uuid.UUID | None:
    return session.scalar(select(OrderItem.order_id).where(OrderItem.product_id == sku))


if __name__ == "__main__":
    try:
        main()
    except DemoDatabaseRefused as exc:
        raise SystemExit(str(exc)) from exc
