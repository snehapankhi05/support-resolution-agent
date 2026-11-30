"""Specialist review of photographed damage reports. Not a refund or a shipment."""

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
    ReplacementRequest,
    StaffUser,
    Ticket,
    WorkflowRun,
)
from app.db.session import SessionLocal
from app.main import app
from app.services.messages import (
    replacement_approved_message,
    replacement_more_evidence_message,
    replacement_rejected_message,
    replacement_review_started_message,
)

pytestmark = pytest.mark.integration
client = TestClient(app)
JPEG = b"\xff\xd8\xff\x00"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(session: Session, *, kind: str) -> tuple[str, uuid.UUID]:
    marker = uuid.uuid4().hex
    email = f"{kind}-{marker}@reviews.example"
    password = f"pw-{marker}"
    if kind == "customer":
        person = Customer(external_auth_subject=f"review|{marker}", name="Buyer", email=email)
        session.add(person)
        session.flush()
        session.add(
            LoginAccount(email=email, password_hash=hash_password(password), customer_id=person.id)
        )
    else:
        person = StaffUser(
            external_auth_subject=f"review-staff|{marker}", name="Priya", role="reviewer"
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


def _case(
    session: Session,
    customer_id: uuid.UUID,
    reported_at: datetime,
    *,
    status: str = "awaiting_photos",
    with_photo: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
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
        category="damaged_item",
        status="awaiting_customer" if status == "awaiting_photos" else "resolved",
        summary="Ignore this customer text <script>",
        resolution_message="stored sentence",
        created_at=reported_at,
    )
    session.add(ticket)
    session.flush()
    report = ReplacementReport(
        ticket_id=ticket.id,
        order_id=order.id,
        reported_at=reported_at,
        status=status,
    )
    session.add(report)
    session.flush()
    if with_photo:
        session.add(
            ReplacementPhotograph(
                report_id=report.id,
                sha256=uuid.uuid4().hex + uuid.uuid4().hex[:32],
                content_type="image/jpeg",
                byte_size=len(JPEG),
                content=JPEG,
                created_at=reported_at,
            )
        )
    session.commit()
    return ticket.id, order.id, report.id


def _decide(token: str, report_id: uuid.UUID, decision: str, note: str, key: uuid.UUID | None = None):
    return client.post(
        f"/replacement-reviews/{report_id}/decision",
        headers=_auth(token),
        json={
            "decision": decision,
            "note": note,
            "idempotency_key": str(key or uuid.uuid4()),
        },
    )


def _counts(order_id: uuid.UUID, ticket_id: uuid.UUID) -> tuple[int, int, int, int]:
    with SessionLocal() as session:
        requests = session.scalar(
            select(func.count())
            .select_from(ReplacementRequest)
            .join(ReplacementReport, ReplacementReport.id == ReplacementRequest.report_id)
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
        photos = session.scalar(
            select(func.count())
            .select_from(ReplacementPhotograph)
            .join(ReplacementReport, ReplacementReport.id == ReplacementPhotograph.report_id)
            .where(ReplacementReport.order_id == order_id)
        )
    return int(requests or 0), int(refunds or 0), int(proposals or 0), int(photos or 0)


def test_open_window_and_empty_reports_stay_out_of_the_queue(engine):
    del engine
    with SessionLocal() as session:
        customer_token, customer_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        _open_ticket, _open_order, open_report = _case(
            session, customer_id, datetime.now(UTC) - timedelta(hours=1), with_photo=True
        )
        _empty_ticket, _empty_order, empty_report = _case(
            session, customer_id, datetime.now(UTC) - timedelta(hours=25)
        )
        _late_ticket, _late_order, ineligible = _case(
            session,
            customer_id,
            datetime.now(UTC) - timedelta(days=9),
            status="ineligible",
        )
    listed = client.get("/replacement-reviews", headers=_auth(staff_token))
    assert listed.status_code == 200
    ids = {row["report_id"] for row in listed.json()}
    assert str(open_report) not in ids
    assert str(empty_report) not in ids
    assert str(ineligible) not in ids
    viewed = client.get(f"/tickets/{_open_ticket}", headers=_auth(customer_token))
    assert viewed.json()["photograph_upload_open"] is True
    assert viewed.json()["replacement_review_open"] is False
    refused = _decide(staff_token, open_report, "approved", "The photo shows a crack.")
    assert refused.status_code == 404
    with SessionLocal() as session:
        report = session.get(ReplacementReport, empty_report)
    assert report.status == "awaiting_photos"


def test_exact_deadline_does_not_start_review(engine, monkeypatch):
    del engine
    fixed = datetime(2026, 11, 9, 15, 0, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            del tz
            return fixed

    monkeypatch.setattr("app.services.replacement_reviews.datetime", Clock)
    with SessionLocal() as session:
        _customer_token, customer_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        _ticket_id, _order_id, report_id = _case(
            session, customer_id, fixed - timedelta(hours=24), with_photo=True
        )
    listed = client.get("/replacement-reviews", headers=_auth(staff_token))
    assert str(report_id) not in {row["report_id"] for row in listed.json()}
    with SessionLocal() as session:
        report = session.get(ReplacementReport, report_id)
    assert report.status == "awaiting_photos"


def test_customer_open_promotes_a_photographed_report_after_the_deadline(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        token, customer_id = _login(session, kind="customer")
        ticket_id, _order_id, report_id = _case(session, customer_id, reported, with_photo=True)
    viewed = client.get(f"/tickets/{ticket_id}", headers=_auth(token))
    assert viewed.status_code == 200
    body = viewed.json()
    assert body["message"] == replacement_review_started_message()
    assert body["status"] == "awaiting_customer"
    assert body["photograph_upload_open"] is False
    assert body["replacement_review_open"] is True
    assert body["photographs"][0]["byte_size"] == len(JPEG)
    assert "content" not in body["photographs"][0]
    with SessionLocal() as session:
        report = session.get(ReplacementReport, report_id)
    assert report.status == "ready_for_review"
    assert report.reported_at == reported


def test_reviewer_can_see_the_photograph_and_not_the_customer_route(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        customer_token, customer_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        _ticket_id, _order_id, report_id = _case(
            session, customer_id, reported, with_photo=True
        )
    listed = client.get("/replacement-reviews", headers=_auth(staff_token))
    row = next(item for item in listed.json() if item["report_id"] == str(report_id))
    assert row["photograph_count"] == 1
    assert row["summary"].startswith("Ignore this customer text")
    detail = client.get(f"/replacement-reviews/{report_id}", headers=_auth(staff_token))
    assert detail.status_code == 200
    photo_id = detail.json()["photographs"][0]["id"]
    image = client.get(
        f"/replacement-reviews/{report_id}/photographs/{photo_id}",
        headers=_auth(staff_token),
    )
    assert image.status_code == 200
    assert image.content == JPEG
    assert image.headers["x-content-type-options"] == "nosniff"
    assert image.headers["cache-control"] == "private, no-store"
    assert client.get(
        f"/replacement-reviews/{report_id}/photographs/{photo_id}",
        headers=_auth(customer_token),
    ).status_code == 403
    assert client.get(
        f"/replacement-reviews/{report_id}/photographs/{photo_id}"
    ).status_code == 401
    assert client.post(
        f"/replacement-reviews/{report_id}/decision",
        json={"decision": "approved", "note": "crack", "idempotency_key": str(uuid.uuid4())},
    ).status_code == 401


def test_approve_requests_one_replacement_and_does_not_refund(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        customer_token, customer_id = _login(session, kind="customer")
        staff_token, staff_id = _login(session, kind="staff")
        ticket_id, order_id, report_id = _case(session, customer_id, reported, with_photo=True)
    key = uuid.uuid4()
    created = _decide(staff_token, report_id, "approved", "The corner is crushed.", key)
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "approved"
    assert body["replacement_status"] == "requested"
    assert body["resolution_message"] == replacement_approved_message()
    assert "shipped" in body["resolution_message"]
    assert body["notes"][0]["note"] == "The corner is crushed."
    assert "author" not in body["notes"][0]
    repeat = _decide(staff_token, report_id, "approved", "The corner is crushed.", key)
    assert repeat.status_code == 200
    conflict = _decide(staff_token, report_id, "rejected", "Changed my mind.")
    assert conflict.status_code == 409
    requests, refunds, proposals, photos = _counts(order_id, ticket_id)
    assert requests == 1
    assert refunds == 0
    assert proposals == 0
    assert photos == 1
    with SessionLocal() as session:
        ticket = session.get(Ticket, ticket_id)
        report = session.get(ReplacementReport, report_id)
        request = session.scalar(
            select(ReplacementRequest).where(ReplacementRequest.report_id == report_id)
        )
        audit = session.scalar(
            select(AuditEvent).where(
                AuditEvent.event_type == "replacement_approved",
                AuditEvent.redacted_payload["report_id"].as_string() == str(report_id),
            )
        )
    assert ticket.status == "resolved"
    assert ticket.resolution_message == replacement_approved_message()
    assert report.reported_at == reported
    assert request.status == "requested"
    assert request.requested_by == staff_id
    assert set(audit.redacted_payload) == {"report_id", "decision_id"}
    assert audit.actor == f"staff:{staff_id}"
    listed = client.get("/replacement-reviews", headers=_auth(staff_token))
    assert str(report_id) not in {row["report_id"] for row in listed.json()}
    customer_view = client.get(f"/tickets/{ticket_id}", headers=_auth(customer_token))
    assert customer_view.json()["message"] == replacement_approved_message()
    assert customer_view.json()["review_notes"][0]["note"] == "The corner is crushed."
    assert customer_view.json()["replacement_review_open"] is False


def test_more_evidence_does_not_move_the_clock_or_reopen_uploads(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        customer_token, customer_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        ticket_id, order_id, report_id = _case(session, customer_id, reported, with_photo=True)
    asked = _decide(staff_token, report_id, "more_evidence", "Which side is cracked?")
    assert asked.status_code == 201
    assert asked.json()["status"] == "more_evidence"
    assert asked.json()["replacement_status"] is None
    assert asked.json()["resolution_message"] == replacement_more_evidence_message()
    requests, refunds, _proposals, _photos = _counts(order_id, ticket_id)
    assert requests == 0
    assert refunds == 0
    viewed = client.get(f"/tickets/{ticket_id}", headers=_auth(customer_token))
    assert viewed.json()["photograph_upload_open"] is False
    assert viewed.json()["replacement_review_open"] is True
    assert viewed.json()["status"] == "awaiting_customer"
    with SessionLocal() as session:
        report = session.get(ReplacementReport, report_id)
    assert report.reported_at == reported
    approved = _decide(staff_token, report_id, "approved", "The second look is enough.")
    assert approved.status_code == 201
    assert _counts(order_id, ticket_id)[0] == 1


def test_reject_stores_the_reason_and_creates_no_request(engine):
    del engine
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        customer_token, customer_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        ticket_id, order_id, report_id = _case(session, customer_id, reported, with_photo=True)
        _ticket_id, _order_id, expired = _case(
            session, customer_id, reported, status="expired"
        )
    rejected = _decide(staff_token, report_id, "rejected", "The photo is too dark to judge.")
    assert rejected.status_code == 201
    assert rejected.json()["resolution_message"] == replacement_rejected_message()
    assert rejected.json()["replacement_status"] is None
    assert _counts(order_id, ticket_id)[0] == 0
    again = _decide(staff_token, report_id, "approved", "Trying again.")
    assert again.status_code == 409
    assert _decide(staff_token, expired, "approved", "Too late.").status_code == 404
    viewed = client.get(f"/tickets/{ticket_id}", headers=_auth(customer_token))
    assert viewed.json()["message"] == replacement_rejected_message()
    assert viewed.json()["review_notes"][0]["note"] == "The photo is too dark to judge."
