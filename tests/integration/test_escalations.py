"""Staff can read escalated tickets. The read does not propose or pay."""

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
    EscalationMessage,
    LoginAccount,
    Order,
    OrderItem,
    RefundOperation,
    StaffUser,
    Ticket,
    WorkflowRun,
)
from app.db.session import SessionLocal
from app.main import app

pytestmark = pytest.mark.integration
client = TestClient(app)

SENTENCE = "A support specialist will review your case."
REVIEWED = "This review did not approve a refund or a replacement."
ALLOWED = {
    "ticket_id",
    "status",
    "category",
    "product_names",
    "resolution_message",
    "summary",
    "messages",
}
MESSAGE_KEYS = {"id", "kind", "body", "created_at"}


def _login(session: Session, *, kind: str, role: str = "reviewer") -> tuple[str, uuid.UUID]:
    marker = uuid.uuid4().hex
    email = f"{kind}-{marker}@example.com"
    password = f"pw-{marker}"
    if kind == "customer":
        person = Customer(external_auth_subject=f"cust|{marker}", name="Buyer", email=email)
        session.add(person)
        session.flush()
        session.add(
            LoginAccount(email=email, password_hash=hash_password(password), customer_id=person.id)
        )
    else:
        person = StaffUser(external_auth_subject=f"staff|{marker}", name="Reviewer", role=role)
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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _order(session: Session, customer_id: uuid.UUID, product_name: str) -> uuid.UUID:
    order = Order(
        customer_id=customer_id,
        status="delivered",
        paid_amount_minor=249900,
        refund_committed_minor=0,
        delivered_at=datetime.now(UTC) - timedelta(days=3),
    )
    session.add(order)
    session.flush()
    session.add(
        OrderItem(
            order_id=order.id,
            product_id="sku-test",
            product_name=product_name,
            quantity=1,
            paid_amount_minor=249900,
        )
    )
    session.commit()
    return order.id


def _ticket(
    session: Session,
    customer_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    status: str,
    category: str,
    message: str | None,
    created_at: datetime,
) -> uuid.UUID:
    ticket = Ticket(
        customer_id=customer_id,
        order_id=order_id,
        category=category,
        status=status,
        summary="Please look at this",
        resolution_message=message,
        created_at=created_at,
    )
    session.add(ticket)
    session.commit()
    return ticket.id


def _ledger_counts(session: Session, ticket_id: uuid.UUID) -> tuple[int, int]:
    proposals = session.scalar(
        select(func.count())
        .select_from(ActionProposal)
        .join(WorkflowRun, WorkflowRun.id == ActionProposal.run_id)
        .where(WorkflowRun.ticket_id == ticket_id)
    )
    refunds = session.scalar(
        select(func.count())
        .select_from(RefundOperation)
        .join(ActionProposal, ActionProposal.id == RefundOperation.proposal_id)
        .join(WorkflowRun, WorkflowRun.id == ActionProposal.run_id)
        .where(WorkflowRun.ticket_id == ticket_id)
    )
    return int(proposals or 0), int(refunds or 0)


def test_reviewer_reads_escalated_tickets_without_creating_a_refund(engine):
    del engine
    with SessionLocal() as session:
        reviewer, _staff = _login(session, kind="staff")
        admin, _admin = _login(session, kind="staff", role="admin")
        owner, customer_id = _login(session, kind="customer")
        other, _other = _login(session, kind="customer")
        order_id = _order(session, customer_id, "Desk lamp")
        first_at = datetime.now(UTC) - timedelta(minutes=2)
        escalated = _ticket(
            session,
            customer_id,
            order_id,
            status="escalated",
            category="damaged_item",
            message=SENTENCE,
            created_at=first_at,
        )
        blank = _ticket(
            session,
            customer_id,
            order_id,
            status="escalated",
            category="refund_request",
            message=None,
            created_at=first_at + timedelta(minutes=1),
        )
        opened = _ticket(
            session,
            customer_id,
            order_id,
            status="open",
            category="order_status",
            message=None,
            created_at=first_at + timedelta(minutes=2),
        )

    missing_auth = client.get("/escalations")
    assert missing_auth.status_code == 401

    listed = client.get("/escalations", headers=_auth(reviewer))
    assert listed.status_code == 200
    rows = {row["ticket_id"]: row for row in listed.json()}
    assert str(escalated) in rows
    assert str(blank) in rows
    assert str(opened) not in rows
    assert set(rows[str(escalated)]) == ALLOWED
    assert rows[str(escalated)]["status"] == "escalated"
    assert rows[str(escalated)]["category"] == "damaged_item"
    assert rows[str(escalated)]["product_names"] == ["Desk lamp"]
    assert rows[str(escalated)]["summary"] == "Please look at this"
    assert rows[str(escalated)]["resolution_message"] == SENTENCE
    assert rows[str(escalated)]["messages"] == []
    assert rows[str(blank)]["resolution_message"] is None
    ids = [row["ticket_id"] for row in listed.json()]
    assert ids.index(str(escalated)) < ids.index(str(blank))

    detail = client.get(f"/escalations/{escalated}", headers=_auth(admin))
    assert detail.status_code == 200
    assert detail.json() == rows[str(escalated)]

    hidden = client.get(f"/escalations/{opened}", headers=_auth(reviewer))
    absent = client.get(f"/escalations/{uuid.uuid4()}", headers=_auth(reviewer))
    assert hidden.status_code == 404
    assert absent.status_code == 404
    assert hidden.json() == absent.json()
    assert hidden.json()["detail"] == "ticket not found"

    assert client.get("/escalations", headers=_auth(owner)).status_code == 403
    assert client.get(f"/escalations/{escalated}", headers=_auth(owner)).status_code == 403
    assert client.get("/tickets", headers=_auth(reviewer)).status_code == 403
    assert client.get(f"/tickets/{escalated}", headers=_auth(reviewer)).status_code == 403
    assert client.get(f"/tickets/{escalated}", headers=_auth(other)).status_code == 404
    own = client.get(f"/tickets/{escalated}", headers=_auth(owner))
    assert own.status_code == 200
    assert own.json()["summary"] == "Please look at this"

    proposals = client.get("/proposals", headers=_auth(reviewer))
    assert proposals.status_code == 200
    assert all(row["customer_context"]["ticket_id"] != str(escalated) for row in proposals.json())
    assert all("amount_minor" in row["proposal_evidence"] for row in proposals.json())

    with SessionLocal() as session:
        assert _ledger_counts(session, escalated) == (0, 0)
        assert _ledger_counts(session, blank) == (0, 0)


def test_reviewer_reply_and_resolve_do_not_create_a_refund(engine):
    del engine
    with SessionLocal() as session:
        reviewer, staff_id = _login(session, kind="staff")
        owner, customer_id = _login(session, kind="customer")
        other, _other = _login(session, kind="customer")
        order_id = _order(session, customer_id, "Headphones")
        escalated = _ticket(
            session,
            customer_id,
            order_id,
            status="escalated",
            category="damaged_item",
            message=SENTENCE,
            created_at=datetime.now(UTC),
        )
        opened = _ticket(
            session,
            customer_id,
            order_id,
            status="open",
            category="order_status",
            message=None,
            created_at=datetime.now(UTC),
        )

    reply_key = str(uuid.uuid4())
    reply = {
        "body": "  We received the damage report and a specialist is reading it.  ",
        "idempotency_key": reply_key,
    }
    denied = client.post(f"/escalations/{escalated}/replies", json=reply, headers=_auth(owner))
    assert denied.status_code == 403

    missing = client.post(
        f"/escalations/{uuid.uuid4()}/replies",
        json=reply,
        headers=_auth(reviewer),
    )
    hidden = client.post(
        f"/escalations/{opened}/replies",
        json={"body": "Hello", "idempotency_key": str(uuid.uuid4())},
        headers=_auth(reviewer),
    )
    assert missing.status_code == 404
    assert hidden.status_code == 404
    assert missing.json() == hidden.json()
    assert missing.json()["detail"] == "ticket not found"

    extra = client.post(
        f"/escalations/{escalated}/replies",
        json={**reply, "amount_minor": 100},
        headers=_auth(reviewer),
    )
    blank = client.post(
        f"/escalations/{escalated}/replies",
        json={"body": "   ", "idempotency_key": str(uuid.uuid4())},
        headers=_auth(reviewer),
    )
    assert extra.status_code == 422
    assert blank.status_code == 422

    first = client.post(f"/escalations/{escalated}/replies", json=reply, headers=_auth(reviewer))
    assert first.status_code == 200
    saved = first.json()
    assert saved["status"] == "escalated"
    assert saved["resolution_message"] == SENTENCE
    assert saved["summary"] == "Please look at this"
    assert "amount_minor" not in saved
    assert len(saved["messages"]) == 1
    assert set(saved["messages"][0]) == MESSAGE_KEYS
    assert saved["messages"][0]["kind"] == "specialist_reply"
    assert saved["messages"][0]["body"] == (
        "We received the damage report and a specialist is reading it."
    )

    again = client.post(f"/escalations/{escalated}/replies", json=reply, headers=_auth(reviewer))
    assert again.status_code == 200
    assert again.json()["messages"] == saved["messages"]

    clash = client.post(
        f"/escalations/{escalated}/replies",
        json={"body": "A different reply", "idempotency_key": reply_key},
        headers=_auth(reviewer),
    )
    assert clash.status_code == 409

    own = client.get(f"/tickets/{escalated}", headers=_auth(owner))
    assert own.status_code == 200
    assert own.json()["message"] == SENTENCE
    assert own.json()["updates"] == saved["messages"]
    assert client.get(f"/tickets/{escalated}", headers=_auth(other)).status_code == 404

    resolve_key = str(uuid.uuid4())
    note = {"note": "The photos were enough to close this review.", "idempotency_key": resolve_key}
    closed = client.post(
        f"/escalations/{escalated}/resolve", json=note, headers=_auth(reviewer)
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "resolved"
    assert closed.json()["resolution_message"] == REVIEWED
    assert [row["kind"] for row in closed.json()["messages"]] == [
        "specialist_reply",
        "resolution_note",
    ]
    assert closed.json()["messages"][1]["body"] == note["note"]

    replay = client.post(
        f"/escalations/{escalated}/resolve", json=note, headers=_auth(reviewer)
    )
    assert replay.status_code == 200
    assert replay.json()["messages"] == closed.json()["messages"]

    second = client.post(
        f"/escalations/{escalated}/resolve",
        json={"note": "Closing again", "idempotency_key": str(uuid.uuid4())},
        headers=_auth(reviewer),
    )
    late_reply = client.post(
        f"/escalations/{escalated}/replies",
        json={"body": "One more note", "idempotency_key": str(uuid.uuid4())},
        headers=_auth(reviewer),
    )
    assert second.status_code == 409
    assert late_reply.status_code == 409

    listed = client.get("/escalations", headers=_auth(reviewer))
    assert all(row["ticket_id"] != str(escalated) for row in listed.json())
    detail = client.get(f"/escalations/{escalated}", headers=_auth(reviewer))
    assert detail.status_code == 200
    assert detail.json()["status"] == "resolved"
    assert detail.json()["resolution_message"] == REVIEWED

    finished = client.get(f"/tickets/{escalated}", headers=_auth(owner))
    assert finished.status_code == 200
    assert finished.json()["message"] == REVIEWED
    assert finished.json()["status"] == "resolved"
    assert finished.json()["updates"] == closed.json()["messages"]
    assert client.get("/tickets", headers=_auth(reviewer)).status_code == 403

    with SessionLocal() as session:
        assert _ledger_counts(session, escalated) == (0, 0)
        stored = session.get(Ticket, escalated)
        assert stored is not None
        assert stored.status == "resolved"
        assert stored.resolution_message == REVIEWED
        replies = session.scalars(
            select(EscalationMessage).where(EscalationMessage.ticket_id == escalated)
        ).all()
        assert len(replies) == 2
        assert {row.author_staff_id for row in replies} == {staff_id}
        audits = session.scalars(
            select(AuditEvent).where(
                AuditEvent.redacted_payload["ticket_id"].as_string() == str(escalated)
            )
        ).all()
        assert len(audits) == 2
        assert {row.event_type for row in audits} == {"escalation_reply", "escalation_resolved"}
        assert {row.actor for row in audits} == {f"staff:{staff_id}"}
        for row in audits:
            assert set(row.redacted_payload) == {"ticket_id", "message_id"}
            assert "Please look at this" not in str(row.redacted_payload)
            assert "photos were enough" not in str(row.redacted_payload)


def test_seed_clear_deletes_specialist_messages_before_tickets(engine):
    del engine
    from scripts.seed import clear_seed

    marker = uuid.uuid4().hex
    with SessionLocal() as session:
        customer = Customer(
            external_auth_subject=f"seed|buyer-{marker}",
            name="Seed Buyer",
            email=f"seed-buyer-{marker}@example.com",
        )
        reviewer = StaffUser(
            external_auth_subject=f"seed|staff-{marker}",
            name="Seed Reviewer",
            role="reviewer",
        )
        session.add_all([customer, reviewer])
        session.flush()
        ticket = Ticket(
            customer_id=customer.id,
            category="damaged_item",
            status="escalated",
            summary="Cracked on arrival",
            resolution_message=SENTENCE,
        )
        session.add(ticket)
        session.flush()
        message = EscalationMessage(
            ticket_id=ticket.id,
            author_staff_id=reviewer.id,
            kind="specialist_reply",
            body="We are reading the damage report.",
            idempotency_key=str(uuid.uuid4()),
        )
        session.add(message)
        session.commit()
        customer_id, reviewer_id, ticket_id, message_id = (
            customer.id,
            reviewer.id,
            ticket.id,
            message.id,
        )
        clear_seed(session)
        session.commit()
        assert session.get(EscalationMessage, message_id) is None
        assert session.get(Ticket, ticket_id) is None
        assert session.get(Customer, customer_id) is None
        assert session.get(StaffUser, reviewer_id) is None
