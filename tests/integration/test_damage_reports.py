"""Damage reports stay off the refund ledger."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.db.models import Order, RefundOperation, ReplacementReport, Ticket, WorkflowRun
from app.services.messages import (
    damage_not_delivered_message,
    damage_report_exists_message,
    damage_report_recorded_message,
    damage_window_closed_message,
)
from app.workflows.support_graph import workflow_config
from tests.integration.test_refund_execution import RecordingProvider, _factory
from tests.integration.test_support_graph import _case, _counts, _graph

pytestmark = pytest.mark.integration

DELIVERED = datetime(2026, 11, 1, 15, 0, tzinfo=UTC)


def test_seventh_day_records_the_ticket_timestamp(engine):
    del engine
    bind, sessions = _factory()
    reported = DELIVERED + timedelta(days=7)
    with sessions.begin() as session:
        ticket_id, run_id, thread_id = _case(session, category="damaged_item")
        ticket = session.get(Ticket, ticket_id)
        order = session.get(Order, ticket.order_id)
        order.delivered_at = DELIVERED
        ticket.created_at = reported
    provider = RecordingProvider()
    graph, _provider = _graph(provider)
    try:
        result = graph.invoke({"ticket_id": str(ticket_id)}, workflow_config(thread_id))
        _proposals, operations, run_status, ticket_status = _counts(sessions, run_id)
        assert "photograph" in result["message"]
        assert operations == 0
        assert provider.calls == []
        assert run_status == "completed"
        assert ticket_status == "awaiting_customer"
        with sessions() as session:
            report = session.scalar(
                select(ReplacementReport).where(ReplacementReport.ticket_id == ticket_id)
            )
        assert report is not None
        assert report.status == "awaiting_photos"
        assert report.reported_at == reported
    finally:
        bind.dispose()


def test_report_after_seven_days_creates_no_refund(engine):
    del engine
    bind, sessions = _factory()
    with sessions.begin() as session:
        ticket_id, run_id, thread_id = _case(session, category="damaged_item")
        ticket = session.get(Ticket, ticket_id)
        order = session.get(Order, ticket.order_id)
        order.delivered_at = DELIVERED
        ticket.created_at = DELIVERED + timedelta(days=7, seconds=1)
        order_id = order.id
    provider = RecordingProvider()
    graph, _provider = _graph(provider)
    try:
        result = graph.invoke({"ticket_id": str(ticket_id)}, workflow_config(thread_id))
        _proposals, operations, run_status, ticket_status = _counts(sessions, run_id)
        assert result["message"] == damage_window_closed_message()
        assert operations == 0
        assert provider.calls == []
        assert run_status == "completed"
        assert ticket_status == "resolved"
        with sessions() as session:
            report = session.scalar(
                select(ReplacementReport).where(ReplacementReport.order_id == order_id)
            )
            refunds = session.scalar(
                select(func.count())
                .select_from(RefundOperation)
                .where(RefundOperation.order_id == order_id)
            )
        assert report is not None
        assert report.status == "ineligible"
        assert report.reported_at == DELIVERED + timedelta(days=7, seconds=1)
        assert refunds == 0
    finally:
        bind.dispose()


def test_second_report_does_not_move_the_first_timestamp(engine):
    del engine
    bind, sessions = _factory()
    with sessions.begin() as session:
        ticket_id, _first_run_id, thread_id = _case(session, category="damaged_item", delivered_days=1)
        ticket = session.get(Ticket, ticket_id)
        order_id = ticket.order_id
    provider = RecordingProvider()
    graph, _provider = _graph(provider)
    try:
        graph.invoke({"ticket_id": str(ticket_id)}, workflow_config(thread_id))
        with sessions() as session:
            first = session.scalar(
                select(ReplacementReport).where(ReplacementReport.order_id == order_id)
            )
            first_reported = first.reported_at
        with sessions.begin() as session:
            original = session.get(Ticket, ticket_id)
            later = Ticket(
                customer_id=original.customer_id,
                order_id=order_id,
                category="damaged_item",
                status="open",
                summary="second report",
                created_at=first_reported + timedelta(days=3),
            )
            session.add(later)
            session.flush()
            second_run = WorkflowRun(
                ticket_id=later.id,
                thread_id=f"graph-second-{later.id}",
                status="running",
            )
            session.add(second_run)
            session.flush()
            later_id, second_run_id, second_thread = later.id, second_run.id, second_run.thread_id
        result = graph.invoke({"ticket_id": str(later_id)}, workflow_config(second_thread))
        _proposals, operations, run_status, ticket_status = _counts(sessions, second_run_id)
        assert result["message"] == damage_report_exists_message()
        assert operations == 0
        assert run_status == "completed"
        assert ticket_status == "resolved"
        with sessions() as session:
            rows = session.scalars(
                select(ReplacementReport).where(ReplacementReport.order_id == order_id)
            ).all()
            refunds = session.scalar(
                select(func.count())
                .select_from(RefundOperation)
                .where(RefundOperation.order_id == order_id)
            )
        assert len(rows) == 1
        assert rows[0].reported_at == first_reported
        assert rows[0].ticket_id == ticket_id
        assert refunds == 0
    finally:
        bind.dispose()


def test_second_run_on_the_same_ticket_completes_without_changing_the_report(engine):
    del engine
    bind, sessions = _factory()
    with sessions.begin() as session:
        ticket_id, first_run_id, thread_id = _case(
            session, category="damaged_item", delivered_days=1
        )
        order_id = session.get(Ticket, ticket_id).order_id
    provider = RecordingProvider()
    graph, _provider = _graph(provider)
    try:
        graph.invoke({"ticket_id": str(ticket_id)}, workflow_config(thread_id))
        with sessions() as session:
            ticket = session.get(Ticket, ticket_id)
            report = session.scalar(
                select(ReplacementReport).where(ReplacementReport.ticket_id == ticket_id)
            )
            first_reported = report.reported_at
            ticket_status_before = ticket.status
            ticket_message = ticket.resolution_message
            ticket_updated_at = ticket.updated_at
        with sessions.begin() as session:
            second_run = WorkflowRun(
                ticket_id=ticket_id,
                thread_id=f"graph-same-{ticket_id}",
                status="running",
            )
            session.add(second_run)
            session.flush()
            second_run_id, second_thread = second_run.id, second_run.thread_id
        result = graph.invoke({"ticket_id": str(ticket_id)}, workflow_config(second_thread))
        _proposals, operations, run_status, ticket_status = _counts(sessions, second_run_id)
        assert result["message"] == damage_report_recorded_message()
        assert operations == 0
        assert run_status == "completed"
        assert ticket_status == ticket_status_before
        with sessions() as session:
            ticket = session.get(Ticket, ticket_id)
            rows = session.scalars(
                select(ReplacementReport).where(ReplacementReport.order_id == order_id)
            ).all()
            refunds = session.scalar(
                select(func.count())
                .select_from(RefundOperation)
                .where(RefundOperation.order_id == order_id)
            )
            first_run = session.get(WorkflowRun, first_run_id)
        assert len(rows) == 1
        assert rows[0].reported_at == first_reported
        assert rows[0].ticket_id == ticket_id
        assert rows[0].status == "awaiting_photos"
        assert ticket.status == ticket_status_before
        assert ticket.resolution_message == ticket_message
        assert ticket.resolution_message == damage_report_recorded_message()
        assert ticket.updated_at == ticket_updated_at
        assert first_run.status == "completed"
        assert refunds == 0
    finally:
        bind.dispose()


def test_undelivered_order_does_not_record_a_report(engine):
    del engine
    bind, sessions = _factory()
    with sessions.begin() as session:
        ticket_id, run_id, thread_id = _case(session, category="damaged_item")
        ticket = session.get(Ticket, ticket_id)
        order = session.get(Order, ticket.order_id)
        order.status = "placed"
        order.delivered_at = None
        order_id = order.id
    provider = RecordingProvider()
    graph, _provider = _graph(provider)
    try:
        result = graph.invoke({"ticket_id": str(ticket_id)}, workflow_config(thread_id))
        _proposals, operations, _run_status, ticket_status = _counts(sessions, run_id)
        assert result["message"] == damage_not_delivered_message()
        assert operations == 0
        assert provider.calls == []
        assert ticket_status == "resolved"
        with sessions() as session:
            report = session.scalar(
                select(ReplacementReport).where(ReplacementReport.order_id == order_id)
            )
        assert report is None
    finally:
        bind.dispose()
