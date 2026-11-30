"""Lookup-before-pay recovery. These tests commit only to support_test."""

import socket
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import uvicorn
from sqlalchemy import func, select

from app.db.models import (
    ActionProposal,
    Approval,
    Order,
    OrderItem,
    RefundOperation,
    Ticket,
    WorkflowRun,
)
from app.main import app
from app.services.messages import verified_customer_message
from app.services.payments import HttpPaymentProvider, ProviderUnavailable
from app.services.refunds import execute_approved_refund, refund_idempotency_key
from app.worker import resume_reserved_refund
from mock_services.payments.app import create_app
from tests.integration.test_refund_execution import (
    PAID,
    RecordingProvider,
    _approved_case,
    _factory,
)

pytestmark = pytest.mark.integration


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def payment_server(tmp_path):
    app = create_app(tmp_path / "provider.sqlite")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            httpx.get(f"{base_url}/health", timeout=0.2)
            break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:
        server.should_exit = True
        raise RuntimeError("mock payment provider did not start")
    yield base_url
    server.should_exit = True
    thread.join(timeout=5)


def test_changed_provider_payload_does_not_release_or_pay(engine, payment_server):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    key = refund_idempotency_key(proposal_id)
    seeded = httpx.post(
        f"{payment_server}/refunds",
        json={"idempotency_key": key, "amount_minor": 1, "order_id": "other-order"},
        timeout=2,
    )
    assert seeded.status_code == 200
    client = httpx.Client(base_url=payment_server, timeout=2)
    provider = HttpPaymentProvider(payment_server, client=client)
    try:
        result = execute_approved_refund(sessions, proposal_id, provider)
        assert result.outcome == "conflict"
        assert result.provider_called is False
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
            assert operation.status == "reserved"
            assert operation.amount_minor == PAID
            assert order.refund_committed_minor == PAID
        assert httpx.get(f"{payment_server}/stats", timeout=2).json()["attempts"] == 1
    finally:
        client.close()
        bind.dispose()


def test_expired_approval_with_no_provider_record_releases(engine, payment_server):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
        approval = session.scalar(select(Approval).where(Approval.proposal_id == proposal_id))
        approval.expires_at = datetime.now(UTC) - timedelta(hours=1)
        proposal = session.get(ActionProposal, proposal_id)
        run = session.get(WorkflowRun, proposal.run_id)
        ticket = session.get(Ticket, run.ticket_id)
        order = session.get(Order, ticket.order_id)
        order.refund_committed_minor = PAID
        session.add(
            RefundOperation(
                order_id=order.id,
                proposal_id=proposal.id,
                amount_minor=PAID,
                idempotency_key=refund_idempotency_key(proposal.id),
                status="reserved",
            )
        )
    client = httpx.Client(base_url=payment_server, timeout=2)
    provider = HttpPaymentProvider(payment_server, client=client)
    try:
        result = execute_approved_refund(sessions, proposal_id, provider)
        assert result.outcome == "rejected"
        assert result.reason == "approval_expired"
        assert result.provider_called is False
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
            assert operation.status == "failed"
            assert order.refund_committed_minor == 0
        assert httpx.get(f"{payment_server}/stats", timeout=2).json()["attempts"] == 0
    finally:
        client.close()
        bind.dispose()


def test_failed_lookup_leaves_unknown_unchanged(engine):
    bind, sessions = _factory()

    class LookupFails(RecordingProvider):
        def __init__(self):
            super().__init__(error=ProviderUnavailable("timed out"))
            self.lookups = 0

        def lookup_refund(self, *, idempotency_key: str):
            self.lookups += 1
            if self.lookups == 1:
                return
            raise ProviderUnavailable("lookup down")

    provider = LookupFails()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    try:
        first = execute_approved_refund(sessions, proposal_id, provider)
        second = execute_approved_refund(sessions, proposal_id, provider)
        assert first.outcome == "unknown"
        assert second.reason == "lookup_unavailable"
        assert second.provider_called is False
        assert len(provider.calls) == 1
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            assert operation.status == "unknown"
    finally:
        bind.dispose()


def test_ten_parallel_payments_post_once(engine, payment_server):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    barrier = threading.Barrier(10)
    results = []
    errors = []
    lock = threading.Lock()

    def attempt():
        barrier.wait()
        client = httpx.Client(base_url=payment_server, timeout=2)
        provider = HttpPaymentProvider(payment_server, client=client)
        try:
            result = execute_approved_refund(sessions, proposal_id, provider)
            with lock:
                results.append(result)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)
        finally:
            client.close()

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert errors == []
        assert sum(1 for result in results if result.provider_called) == 1
        assert sum(1 for result in results if result.outcome == "succeeded") == 1
        assert httpx.get(f"{payment_server}/stats", timeout=2).json()["attempts"] == 1
        with sessions() as session:
            operations = session.scalars(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            ).all()
            assert len(operations) == 1
            assert operations[0].status == "succeeded"
    finally:
        bind.dispose()


class _LookupDown(RecordingProvider):
    def lookup_refund(self, *, idempotency_key: str) -> None:
        raise ProviderUnavailable("payment provider lookup failed")


class _CreateDown(RecordingProvider):
    def create_refund(self, *, idempotency_key: str, amount_minor: int, order_id: str):
        self.calls.append(idempotency_key)
        raise ProviderUnavailable("payment provider status 500")


def _bind_resume_provider(monkeypatch, payment_server: str) -> None:
    class _Bound(HttpPaymentProvider):
        def __init__(
            self,
            base_url: str,
            client: httpx.Client | None = None,
            timeout: float = 5.0,
        ):
            super().__init__(payment_server, client=client, timeout=timeout)

    monkeypatch.setattr("app.worker.HttpPaymentProvider", _Bound)


def _reserve_while_provider_is_down(sessions, proposal_id):
    result = execute_approved_refund(sessions, proposal_id, _LookupDown())
    assert result.reason == "lookup_unavailable"
    assert result.provider_called is False
    return result


def _stats(payment_server: str) -> dict:
    return httpx.get(f"{payment_server}/stats", timeout=2).json()


def test_resume_sends_once_after_the_provider_returns(engine, payment_server, monkeypatch):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    try:
        _reserve_while_provider_is_down(sessions, proposal_id)
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
            proposal = session.get(ActionProposal, proposal_id)
            run = session.get(WorkflowRun, proposal.run_id)
            ticket = session.get(Ticket, run.ticket_id)
            assert operation.status == "reserved"
            assert order.refund_committed_minor == PAID
            assert (
                verified_customer_message(
                    ticket.status,
                    operation.status,
                    operation.amount_minor,
                    proposal_status=proposal.status,
                )
                is None
            )
        _bind_resume_provider(monkeypatch, payment_server)
        first = resume_reserved_refund(str(proposal_id))
        second = resume_reserved_refund(str(proposal_id))
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
            proposal = session.get(ActionProposal, proposal_id)
            run = session.get(WorkflowRun, proposal.run_id)
            ticket = session.get(Ticket, run.ticket_id)
            rows = session.scalar(
                select(func.count())
                .select_from(RefundOperation)
                .where(RefundOperation.proposal_id == proposal_id)
            )
        sentence = verified_customer_message(
            ticket.status,
            operation.status,
            operation.amount_minor,
            proposal_status=proposal.status,
        )
        paths = " ".join(app.openapi()["paths"])
        assert first == "succeeded"
        assert second == "already_recorded"
        assert operation.status == "succeeded"
        assert operation.idempotency_key == refund_idempotency_key(proposal_id)
        assert order.refund_committed_minor == PAID
        assert proposal.status == "executed"
        assert ticket.status == "resolved"
        assert rows == 1
        assert sentence == "Your refund of ₹500 has been confirmed."
        assert _stats(payment_server)["attempts"] == 1
        assert _stats(payment_server)["operations"] == 1
        assert "execute_approved_refund" not in paths
        assert "resume_reserved" not in paths
    finally:
        bind.dispose()


def test_resume_adopts_a_provider_record_without_posting_again(engine, payment_server, monkeypatch):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    try:
        _reserve_while_provider_is_down(sessions, proposal_id)
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order_id = str(operation.order_id)
        seeded = httpx.post(
            f"{payment_server}/refunds",
            json={
                "idempotency_key": refund_idempotency_key(proposal_id),
                "amount_minor": PAID,
                "order_id": order_id,
            },
            timeout=2,
        )
        assert seeded.status_code == 200
        _bind_resume_provider(monkeypatch, payment_server)
        outcome = resume_reserved_refund(str(proposal_id))
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
        assert outcome == "succeeded"
        assert operation.status == "succeeded"
        assert _stats(payment_server)["attempts"] == 1
        assert _stats(payment_server)["operations"] == 1
    finally:
        bind.dispose()


def test_two_resumes_send_one_payment(engine, payment_server, monkeypatch):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    _reserve_while_provider_is_down(sessions, proposal_id)
    _bind_resume_provider(monkeypatch, payment_server)
    barrier = threading.Barrier(2)
    results = []
    errors = []
    lock = threading.Lock()

    def attempt():
        barrier.wait()
        try:
            outcome = resume_reserved_refund(str(proposal_id))
            with lock:
                results.append(outcome)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        with sessions() as session:
            rows = session.scalar(
                select(func.count())
                .select_from(RefundOperation)
                .where(RefundOperation.proposal_id == proposal_id)
            )
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
        assert errors == []
        assert rows == 1
        assert operation.status == "succeeded"
        assert _stats(payment_server)["attempts"] == 1
        assert _stats(payment_server)["operations"] == 1
        assert results.count("succeeded") == 1
    finally:
        bind.dispose()


def test_expired_approval_releases_a_reserved_refund_without_a_post(engine, payment_server, monkeypatch):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    try:
        _reserve_while_provider_is_down(sessions, proposal_id)
        with sessions.begin() as session:
            approval = session.scalar(select(Approval).where(Approval.proposal_id == proposal_id))
            approval.expires_at = datetime.now(UTC) - timedelta(hours=1)
        _bind_resume_provider(monkeypatch, payment_server)
        outcome = resume_reserved_refund(str(proposal_id))
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
        assert outcome == "rejected"
        assert operation.status == "failed"
        assert order.refund_committed_minor == 0
        assert _stats(payment_server)["attempts"] == 0
    finally:
        bind.dispose()


def test_a_changed_amount_releases_a_reserved_refund_without_a_post(engine, payment_server, monkeypatch):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    try:
        _reserve_while_provider_is_down(sessions, proposal_id)
        with sessions.begin() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
            item = session.scalar(select(OrderItem).where(OrderItem.order_id == order.id))
            item.paid_amount_minor = PAID // 2
        _bind_resume_provider(monkeypatch, payment_server)
        outcome = resume_reserved_refund(str(proposal_id))
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
        assert outcome == "rejected"
        assert operation.status == "failed"
        assert order.refund_committed_minor == 0
        assert _stats(payment_server)["attempts"] == 0
    finally:
        bind.dispose()


def test_unknown_refund_is_not_sent_again(engine, payment_server, monkeypatch):
    bind, sessions = _factory()
    with sessions.begin() as session:
        proposal_id = _approved_case(session)
    try:
        first = execute_approved_refund(sessions, proposal_id, _CreateDown())
        assert first.outcome == "unknown"
        assert first.provider_called is True
        _bind_resume_provider(monkeypatch, payment_server)
        outcome = resume_reserved_refund(str(proposal_id))
        with sessions() as session:
            operation = session.scalar(
                select(RefundOperation).where(RefundOperation.proposal_id == proposal_id)
            )
            order = session.get(Order, operation.order_id)
        assert outcome == "unknown"
        assert operation.status == "unknown"
        assert order.refund_committed_minor == PAID
        assert _stats(payment_server)["attempts"] == 0
    finally:
        bind.dispose()
