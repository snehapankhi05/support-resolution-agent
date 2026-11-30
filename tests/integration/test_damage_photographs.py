"""Photograph upload stays off the refund ledger and honors the 24-hour clock."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password
from app.db.models import (
    ActionProposal,
    AuditEvent,
    Customer,
    LoginAccount,
    Order,
    RefundOperation,
    ReplacementPhotograph,
    ReplacementReport,
    StaffUser,
    Ticket,
    WorkflowRun,
)
from app.db.session import SessionLocal
from app.main import app
from app.services.messages import (
    damage_photograph_missed_message,
    damage_photograph_received_message,
    damage_report_recorded_message,
)

pytestmark = pytest.mark.integration
client = TestClient(app)

JPEG = b"\xff\xd8\xff\x00"
PNG = b"\x89PNG\r\n\x1a\nrest"
WEBP = b"RIFF\x00\x00\x00\x00WEBP"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(session: Session, *, kind: str) -> tuple[str, uuid.UUID]:
    marker = uuid.uuid4().hex
    email = f"{kind}-{marker}@photos.example"
    password = f"pw-{marker}"
    if kind == "customer":
        person = Customer(external_auth_subject=f"photo|{marker}", name="Buyer", email=email)
        session.add(person)
        session.flush()
        session.add(
            LoginAccount(email=email, password_hash=hash_password(password), customer_id=person.id)
        )
    else:
        person = StaffUser(
            external_auth_subject=f"photo-staff|{marker}", name="Reviewer", role="reviewer"
        )
        session.add(person)
        session.flush()
        session.add(
            LoginAccount(
                email=email, password_hash=hash_password(password), staff_user_id=person.id
            )
        )
    session.commit()
    token = client.post("/auth/token", json={"email": email, "password": password}).json()[
        "access_token"
    ]
    return token, person.id


def _report(
    session: Session,
    customer_id: uuid.UUID,
    reported_at: datetime,
    *,
    category: str = "damaged_item",
    report_status: str | None = "awaiting_photos",
) -> tuple[uuid.UUID, uuid.UUID]:
    order = Order(
        customer_id=customer_id,
        status="delivered",
        paid_amount_minor=1000,
        refund_committed_minor=0,
        delivered_at=reported_at - timedelta(days=1),
    )
    session.add(order)
    session.flush()
    ticket = Ticket(
        customer_id=customer_id,
        order_id=order.id,
        category=category,
        status="awaiting_customer",
        summary="The item arrived damaged.",
        resolution_message=damage_report_recorded_message(),
        created_at=reported_at,
    )
    session.add(ticket)
    session.flush()
    if report_status is not None:
        session.add(
            ReplacementReport(
                ticket_id=ticket.id,
                order_id=order.id,
                reported_at=reported_at,
                status=report_status,
            )
        )
    session.commit()
    return ticket.id, order.id


def _upload(token: str, ticket_id: uuid.UUID, content: bytes, name: str = "photo.jpg"):
    return client.post(
        f"/tickets/{ticket_id}/photographs",
        headers=_auth(token),
        files={"file": (name, content, "application/octet-stream")},
    )


def _counts(order_id: uuid.UUID, ticket_id: uuid.UUID) -> tuple[int, int, int]:
    with SessionLocal() as session:
        photos = session.scalar(
            select(func.count())
            .select_from(ReplacementPhotograph)
            .join(ReplacementReport, ReplacementReport.id == ReplacementPhotograph.report_id)
            .where(ReplacementReport.order_id == order_id)
        )
        refunds = session.scalar(
            select(func.count())
            .select_from(RefundOperation)
            .where(RefundOperation.order_id == order_id)
        )
        proposals = session.scalar(
            select(func.count())
            .select_from(ActionProposal)
            .join(WorkflowRun, WorkflowRun.id == ActionProposal.run_id)
            .where(WorkflowRun.ticket_id == ticket_id)
        )
    return int(photos or 0), int(refunds or 0), int(proposals or 0)


def test_exact_deadline_stores_one_photograph_and_no_refund(engine, monkeypatch):
    del engine
    fixed = datetime(2026, 11, 9, 15, 0, tzinfo=UTC)
    reported = fixed - timedelta(hours=24)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            del tz
            return fixed

    monkeypatch.setattr("app.services.damage_photographs.datetime", Clock)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    created = _upload(token, ticket_id, JPEG)
    assert created.status_code == 201
    repeat = _upload(token, ticket_id, JPEG)
    assert repeat.status_code == 200
    assert repeat.json()["id"] == created.json()["id"]
    photos, refunds, proposals = _counts(order_id, ticket_id)
    assert photos == 1
    assert refunds == 0
    assert proposals == 0
    with SessionLocal() as session:
        report = session.scalar(
            select(ReplacementReport).where(ReplacementReport.order_id == order_id)
        )
        ticket = session.get(Ticket, ticket_id)
        audit = session.scalar(
            select(AuditEvent).where(
                AuditEvent.event_type == "damage_photograph_accepted",
                AuditEvent.redacted_payload["photograph_id"].as_string() == created.json()["id"],
            )
        )
    assert report.reported_at == reported
    assert report.status == "awaiting_photos"
    assert ticket.status == "awaiting_customer"
    assert ticket.resolution_message == damage_photograph_received_message()
    assert "content" not in audit.redacted_payload
    assert audit.redacted_payload["sha256"]
    body = client.get(
        f"/tickets/{ticket_id}/photographs/{created.json()['id']}",
        headers=_auth(token),
    )
    assert body.status_code == 200
    assert body.content == JPEG
    assert body.headers["content-type"].startswith("image/jpeg")
    assert body.headers["x-content-type-options"] == "nosniff"


def test_one_second_late_closes_without_a_photograph_or_refund(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=24, seconds=1)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    late = _upload(token, ticket_id, JPEG)
    assert late.status_code == 422
    assert late.json()["detail"] == damage_photograph_missed_message()
    photos, refunds, proposals = _counts(order_id, ticket_id)
    assert photos == 0
    assert refunds == 0
    assert proposals == 0
    viewed = client.get(f"/tickets/{ticket_id}", headers=_auth(token))
    assert viewed.status_code == 200
    assert viewed.json()["status"] == "resolved"
    assert viewed.json()["message"] == damage_photograph_missed_message()
    assert viewed.json()["photograph_upload_open"] is False
    with SessionLocal() as session:
        report = session.scalar(
            select(ReplacementReport).where(ReplacementReport.order_id == order_id)
        )
        ticket = session.get(Ticket, ticket_id)
    assert report.status == "expired"
    assert report.reported_at == reported
    assert ticket.status == "resolved"


def test_opening_the_case_closes_an_expired_report(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    viewed = client.get(f"/tickets/{ticket_id}", headers=_auth(token))
    assert viewed.json()["message"] == damage_photograph_missed_message()
    photos, refunds, _proposals = _counts(order_id, ticket_id)
    assert photos == 0
    assert refunds == 0


def test_invalid_file_does_not_create_a_row_or_move_the_clock(engine, monkeypatch):
    del engine
    monkeypatch.setattr(
        "app.services.damage_photographs.MAX_PHOTOGRAPH_BYTES",
        8,
    )
    reported = datetime.now(UTC) - timedelta(hours=1)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    rejected = _upload(token, ticket_id, b"<svg></svg>", "note.svg")
    assert rejected.status_code == 422
    oversized = _upload(token, ticket_id, JPEG + b"0123456789")
    assert oversized.status_code == 422
    photos, refunds, _proposals = _counts(order_id, ticket_id)
    assert photos == 0
    assert refunds == 0
    with SessionLocal() as session:
        report = session.scalar(
            select(ReplacementReport).where(ReplacementReport.order_id == order_id)
        )
    assert report.reported_at == reported
    assert report.status == "awaiting_photos"


def test_second_photograph_does_not_move_the_report_time(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=2)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    assert _upload(token, ticket_id, JPEG).status_code == 201
    assert _upload(token, ticket_id, PNG, "photo.png").status_code == 201
    assert _upload(token, ticket_id, WEBP, "photo.webp").status_code == 201
    photos, refunds, _proposals = _counts(order_id, ticket_id)
    assert photos == 3
    assert refunds == 0
    with SessionLocal() as session:
        report = session.scalar(
            select(ReplacementReport).where(ReplacementReport.order_id == order_id)
        )
    assert report.reported_at == reported


def test_sixth_photograph_is_refused(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(minutes=5)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    for index in range(5):
        content = JPEG + bytes([index + 1])
        assert _upload(token, ticket_id, content).status_code == 201
    refused = _upload(token, ticket_id, JPEG + b"\x06")
    assert refused.status_code == 422
    photos, refunds, _proposals = _counts(order_id, ticket_id)
    assert photos == 5
    assert refunds == 0


def test_other_people_cannot_upload_or_read(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(minutes=5)
    with SessionLocal() as session:
        owner_token, owner_id = _login(session, kind="customer")
        other_token, _other_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        ticket_id, order_id = _report(session, owner_id, reported)
    created = _upload(owner_token, ticket_id, JPEG)
    photo_id = created.json()["id"]
    assert _upload(other_token, ticket_id, PNG, "photo.png").status_code == 404
    assert _upload(staff_token, ticket_id, PNG, "photo.png").status_code == 403
    assert client.post(
        f"/tickets/{ticket_id}/photographs",
        files={"file": ("photo.jpg", JPEG, "image/jpeg")},
    ).status_code == 401
    assert client.get(
        f"/tickets/{ticket_id}/photographs/{photo_id}",
        headers=_auth(other_token),
    ).status_code == 404
    assert client.get(
        f"/tickets/{ticket_id}/photographs/{photo_id}",
        headers=_auth(staff_token),
    ).status_code == 403
    photos, refunds, _proposals = _counts(order_id, ticket_id)
    assert photos == 1
    assert refunds == 0


def test_late_extra_photograph_does_not_close_a_received_report(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=23)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, order_id = _report(session, customer_id, reported)
    assert _upload(token, ticket_id, JPEG).status_code == 201
    with SessionLocal() as session:
        report = session.scalar(
            select(ReplacementReport).where(ReplacementReport.order_id == order_id)
        )
        report.reported_at = datetime.now(UTC) - timedelta(hours=25)
        session.commit()
    late = _upload(token, ticket_id, PNG, "photo.png")
    assert late.status_code == 422
    assert "No photograph was received" not in late.json()["detail"]
    with SessionLocal() as session:
        report = session.scalar(
            select(ReplacementReport).where(ReplacementReport.order_id == order_id)
        )
        ticket = session.get(Ticket, ticket_id)
    assert report.status == "awaiting_photos"
    assert ticket.status == "awaiting_customer"
    assert ticket.resolution_message == damage_photograph_received_message()
    photos, refunds, _proposals = _counts(order_id, ticket_id)
    assert photos == 1
    assert refunds == 0
