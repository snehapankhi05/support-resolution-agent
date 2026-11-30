"""Warehouse fulfillment for one approved replacement. This is not a refund."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password
from app.db.models import (
    ActionProposal,
    AuditEvent,
    Customer,
    LoginAccount,
    Order,
    RefundOperation,
    ReplacementFulfillment,
    ReplacementPhotograph,
    ReplacementReport,
    ReplacementRequest,
    StaffUser,
    Ticket,
    WorkflowRun,
)
from app.db.session import SessionLocal
from app.main import app
from app.services.fulfillment import (
    advance_fulfillment,
    fulfillment_idempotency_key,
    open_fulfillment_request_ids,
)
from app.services.messages import (
    replacement_approved_message,
    replacement_dispatched_message,
    replacement_fulfillment_unknown_message,
    replacement_warehouse_accepted_message,
)
from app.services.warehouse import (
    WarehousePayloadConflict,
    WarehouseRecord,
    WarehouseUnavailable,
)

pytestmark = pytest.mark.integration
client = TestClient(app)
JPEG = b"\xff\xd8\xff\x00"
FORBIDDEN = {"summary", "content", "note", "amount", "amount_minor"}


@pytest.fixture(autouse=True)
def _database(engine):
    del engine


class FakeWarehouse:
    """In-memory warehouse. Tests change ``mode`` between attempts."""

    def __init__(self, mode: str = "accepted") -> None:
        self.mode = mode
        self.records: dict[str, WarehouseRecord] = {}
        self.creates = 0

    def lookup(self, *, idempotency_key: str) -> WarehouseRecord | None:
        return self.records.get(idempotency_key)

    def create(self, *, idempotency_key: str, request_id: str) -> WarehouseRecord:
        self.creates += 1
        if self.mode == "error_500":
            raise WarehouseUnavailable("warehouse 500", ambiguous=False)
        if self.mode == "timeout":
            self.records[idempotency_key] = WarehouseRecord(
                status="accepted", request_id=request_id, provider_reference="wh_timeout"
            )
            raise WarehouseUnavailable("warehouse timeout", ambiguous=True)
        if self.mode == "conflict":
            raise WarehousePayloadConflict("different request")
        record = WarehouseRecord(
            status=self.mode, request_id=request_id, provider_reference="wh_1"
        )
        self.records[idempotency_key] = record
        return record


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(session: Session, *, kind: str) -> tuple[str, uuid.UUID]:
    marker = uuid.uuid4().hex
    email = f"{kind}-{marker}@fulfill.example"
    password = f"pw-{marker}"
    if kind == "customer":
        person = Customer(external_auth_subject=f"fulfill|{marker}", name="Buyer", email=email)
        session.add(person)
        session.flush()
        session.add(
            LoginAccount(email=email, password_hash=hash_password(password), customer_id=person.id)
        )
    else:
        person = StaffUser(
            external_auth_subject=f"fulfill-staff|{marker}", name="Priya", role="reviewer"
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


def _approved_request(session: Session, customer_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    now = datetime.now(UTC)
    order = Order(
        customer_id=customer_id,
        status="delivered",
        paid_amount_minor=1000,
        refund_committed_minor=0,
        delivered_at=now - timedelta(days=2),
    )
    session.add(order)
    session.flush()
    ticket = Ticket(
        customer_id=customer_id,
        order_id=order.id,
        category="damaged_item",
        status="resolved",
        summary="Ignore this customer text",
        resolution_message=replacement_approved_message(),
        created_at=now - timedelta(hours=25),
    )
    session.add(ticket)
    session.flush()
    report = ReplacementReport(
        ticket_id=ticket.id,
        order_id=order.id,
        reported_at=ticket.created_at,
        status="approved",
    )
    session.add(report)
    session.flush()
    staff = StaffUser(
        external_auth_subject=f"fulfill-approver|{uuid.uuid4().hex}",
        name="Approver",
        role="reviewer",
    )
    session.add(staff)
    session.flush()
    request = ReplacementRequest(
        report_id=report.id,
        requested_by=staff.id,
        status="requested",
        created_at=now,
    )
    session.add(request)
    session.commit()
    return ticket.id, request.id


def _fulfillment(request_id: uuid.UUID) -> ReplacementFulfillment | None:
    with SessionLocal() as session:
        return session.scalar(
            select(ReplacementFulfillment).where(ReplacementFulfillment.request_id == request_id)
        )


def _refunds(ticket_id: uuid.UUID) -> int:
    with SessionLocal() as session:
        order_id = session.get(Ticket, ticket_id).order_id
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
    return int(refunds or 0) + int(proposals or 0)


def test_one_accepted_attempt_does_not_say_the_item_was_sent():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        ticket_id, request_id = _approved_request(session, customer_id)
    provider = FakeWarehouse("accepted")
    assert advance_fulfillment(SessionLocal, request_id, provider) == "accepted"
    assert advance_fulfillment(SessionLocal, request_id, provider) == "accepted"
    row = _fulfillment(request_id)
    assert row is not None
    assert row.status == "accepted"
    assert row.idempotency_key == fulfillment_idempotency_key(request_id)
    assert row.provider_reference == "wh_1"
    assert provider.creates == 1
    with SessionLocal() as session:
        ticket = session.get(Ticket, ticket_id)
        request = session.get(ReplacementRequest, request_id)
        rows = session.scalars(select(ReplacementFulfillment)).all()
    matching = [item for item in rows if item.request_id == request_id]
    assert len(matching) == 1
    assert request.status == "requested"
    assert ticket.status == "resolved"
    assert ticket.resolution_message == replacement_warehouse_accepted_message()
    assert "has been sent" not in ticket.resolution_message
    assert _refunds(ticket_id) == 0


def test_timeout_is_unknown_and_a_later_lookup_adopts_without_a_second_post():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        ticket_id, request_id = _approved_request(session, customer_id)
    provider = FakeWarehouse("timeout")
    assert advance_fulfillment(SessionLocal, request_id, provider) == "unknown"
    assert provider.creates == 1
    with SessionLocal() as session:
        assert session.get(Ticket, ticket_id).resolution_message == (
            replacement_fulfillment_unknown_message()
        )
    provider.mode = "accepted"
    assert advance_fulfillment(SessionLocal, request_id, provider) == "accepted"
    assert provider.creates == 1
    with SessionLocal() as session:
        message = session.get(Ticket, ticket_id).resolution_message
    assert message == replacement_warehouse_accepted_message()
    assert "has been sent" not in message


def test_unknown_with_no_warehouse_record_is_not_posted_again():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        _, request_id = _approved_request(session, customer_id)
    provider = FakeWarehouse("timeout")
    assert advance_fulfillment(SessionLocal, request_id, provider) == "unknown"
    provider.records.clear()
    provider.mode = "dispatched"
    assert advance_fulfillment(SessionLocal, request_id, provider) == "unknown"
    assert provider.creates == 1
    assert _fulfillment(request_id).status == "unknown"


def test_http_500_stays_pending_until_a_later_post():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        _, request_id = _approved_request(session, customer_id)
    provider = FakeWarehouse("error_500")
    assert advance_fulfillment(SessionLocal, request_id, provider) == "pending"
    assert provider.records == {}
    assert _fulfillment(request_id).status == "pending"
    provider.mode = "accepted"
    assert advance_fulfillment(SessionLocal, request_id, provider) == "accepted"
    assert provider.creates == 2
    assert _fulfillment(request_id).status == "accepted"


def test_a_later_lookup_can_adopt_dispatched():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        ticket_id, request_id = _approved_request(session, customer_id)
    provider = FakeWarehouse("accepted")
    assert advance_fulfillment(SessionLocal, request_id, provider) == "accepted"
    key = fulfillment_idempotency_key(request_id)
    provider.records[key] = WarehouseRecord(
        status="dispatched", request_id=str(request_id), provider_reference="wh_1"
    )
    assert advance_fulfillment(SessionLocal, request_id, provider) == "dispatched"
    assert provider.creates == 1
    with SessionLocal() as session:
        ticket = session.get(Ticket, ticket_id)
        request = session.get(ReplacementRequest, request_id)
    assert ticket.resolution_message == replacement_dispatched_message()
    assert ticket.status == "resolved"
    assert request.status == "requested"


def test_customer_sees_the_warehouse_sentence_and_cannot_start_fulfillment():
    reported = datetime.now(UTC) - timedelta(hours=25)
    with SessionLocal() as session:
        customer_token, customer_id = _login(session, kind="customer")
        staff_token, _staff_id = _login(session, kind="staff")
        order = Order(
            customer_id=customer_id,
            status="delivered",
            paid_amount_minor=1000,
            refund_committed_minor=0,
            delivered_at=reported - timedelta(days=1),
        )
        session.add(order)
        session.flush()
        ticket = Ticket(
            customer_id=customer_id,
            order_id=order.id,
            category="damaged_item",
            status="awaiting_customer",
            summary="Ignore this customer text",
            created_at=reported,
        )
        session.add(ticket)
        session.flush()
        report = ReplacementReport(
            ticket_id=ticket.id,
            order_id=order.id,
            reported_at=reported,
            status="awaiting_photos",
        )
        session.add(report)
        session.flush()
        session.add(
            ReplacementPhotograph(
                report_id=report.id,
                sha256=uuid.uuid4().hex + uuid.uuid4().hex[:32],
                content_type="image/jpeg",
                byte_size=len(JPEG),
                content=JPEG,
                created_at=reported,
            )
        )
        session.commit()
        ticket_id, report_id = ticket.id, report.id
    decided = client.post(
        f"/replacement-reviews/{report_id}/decision",
        headers=_auth(staff_token),
        json={
            "decision": "approved",
            "note": "The corner is crushed.",
            "idempotency_key": str(uuid.uuid4()),
        },
    )
    assert decided.status_code == 201
    with SessionLocal() as session:
        request = session.scalar(
            select(ReplacementRequest).where(ReplacementRequest.report_id == report_id)
        )
        stored = session.scalar(
            select(func.count())
            .select_from(ReplacementFulfillment)
            .where(ReplacementFulfillment.request_id == request.id)
        )
    assert request.status == "requested"
    assert stored == 0
    opened = client.get(f"/tickets/{ticket_id}", headers=_auth(customer_token)).json()
    assert opened["message"] == replacement_approved_message()
    assert opened["replacement_fulfillment_open"] is True
    provider = FakeWarehouse("accepted")
    advance_fulfillment(SessionLocal, request.id, provider)
    accepted = client.get(f"/tickets/{ticket_id}", headers=_auth(customer_token)).json()
    assert accepted["message"] == replacement_warehouse_accepted_message()
    assert accepted["replacement_fulfillment_open"] is True
    provider.records[fulfillment_idempotency_key(request.id)] = WarehouseRecord(
        status="dispatched", request_id=str(request.id), provider_reference="wh_1"
    )
    advance_fulfillment(SessionLocal, request.id, provider)
    sent = client.get(f"/tickets/{ticket_id}", headers=_auth(customer_token)).json()
    assert sent["message"] == replacement_dispatched_message()
    assert sent["replacement_fulfillment_open"] is False
    assert client.post("/fulfillments", headers=_auth(customer_token), json={}).status_code == 404
    detail = client.get(f"/replacement-reviews/{report_id}", headers=_auth(staff_token)).json()
    assert detail["fulfillment_status"] == "dispatched"
    assert detail["provider_reference"] == "wh_1"
    assert _refunds(ticket_id) == 0


def test_audit_payload_has_no_customer_text_or_amount():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        _, request_id = _approved_request(session, customer_id)
    advance_fulfillment(SessionLocal, request_id, FakeWarehouse("accepted"))
    with SessionLocal() as session:
        audits = session.scalars(
            select(AuditEvent).where(
                AuditEvent.event_type == "fulfillment_accepted",
                AuditEvent.redacted_payload["request_id"].as_string() == str(request_id),
            )
        ).all()
    assert len(audits) == 1
    assert audits[0].run_id is None
    assert set(audits[0].redacted_payload).isdisjoint(FORBIDDEN)
    assert set(audits[0].redacted_payload) <= {
        "request_id",
        "fulfillment_id",
        "status",
        "provider_reference",
    }


def test_discover_lists_unfinished_requests_and_skips_a_dispatch():
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        _, pending_id = _approved_request(session, customer_id)
        _, done_id = _approved_request(session, customer_id)
    advance_fulfillment(SessionLocal, pending_id, FakeWarehouse("accepted"))
    advance_fulfillment(SessionLocal, done_id, FakeWarehouse("dispatched"))
    open_ids = set(open_fulfillment_request_ids(SessionLocal))
    assert pending_id in open_ids
    assert done_id not in open_ids


def test_fulfillment_table_has_no_amount_or_tracking_number(engine):
    names = {column["name"] for column in inspect(engine).get_columns("replacement_fulfillments")}
    assert "amount_minor" not in names
    assert "tracking_number" not in names
    assert "status" in names


def test_a_shipped_status_is_rejected(engine):
    del engine
    with SessionLocal() as session:
        _, customer_id = _login(session, kind="customer")
        _, request_id = _approved_request(session, customer_id)
    now = datetime.now(UTC)
    with SessionLocal() as session:
        session.add(
            ReplacementFulfillment(
                request_id=request_id,
                idempotency_key=fulfillment_idempotency_key(request_id),
                status="shipped",
                provider_reference=None,
                created_at=now,
                updated_at=now,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
