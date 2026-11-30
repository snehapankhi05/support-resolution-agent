"""Reconciliation scheduling publishes an operation id and a retry delay."""

import uuid

import pytest

from app.services.reconciliation import ReconcileResult
from app.worker import (
    advance_replacement,
    celery_app,
    complete_reconcile_attempt,
    enqueue_fulfillment,
    enqueue_reconciliation,
    enqueue_reserved_resume,
    fulfillment_queue,
    reconcile_payment,
    reconciliation_queue,
    resume_reserved_refund,
)


def test_enqueue_publishes_the_operation_id(monkeypatch):
    published: list[tuple[list[str], str]] = []

    def apply_async(*, args: list[str], queue: str) -> None:
        published.append((args, queue))

    monkeypatch.setattr(reconcile_payment, "apply_async", apply_async)
    operation_id = uuid.uuid4()
    enqueue_reconciliation(operation_id)
    assert published == [([str(operation_id)], reconciliation_queue())]
    assert reconcile_payment.name == "payments.reconcile"
    assert reconcile_payment.max_retries == 8


def test_beat_publishes_discovery_on_an_interval():
    entry = celery_app.conf.beat_schedule["discover-open-refunds"]
    assert entry["task"] == "payments.discover"
    assert entry["schedule"] == 60.0
    assert entry["options"]["queue"] == reconciliation_queue()
    warehouse = celery_app.conf.beat_schedule["discover-open-fulfillments"]
    assert warehouse["task"] == "fulfillment.discover"
    assert warehouse["schedule"] == 60.0
    assert warehouse["options"]["queue"] == fulfillment_queue()
    assert entry["options"]["queue"] != warehouse["options"]["queue"]


def test_payment_and_warehouse_queues_differ_by_default(monkeypatch):
    monkeypatch.delenv("RECONCILE_QUEUE", raising=False)
    monkeypatch.delenv("FULFILLMENT_QUEUE", raising=False)
    assert reconciliation_queue() == "celery"
    assert fulfillment_queue() == "fulfillment"


def test_resume_and_fulfillment_publish_on_separate_queues(monkeypatch):
    published: list[tuple[str, str]] = []

    def publish_resume(*, args: list[str], queue: str) -> None:
        published.append(("resume", queue))

    def publish_fulfillment(*, args: list[str], queue: str) -> None:
        published.append(("fulfillment", queue))

    monkeypatch.setattr(resume_reserved_refund, "apply_async", publish_resume)
    monkeypatch.setattr(advance_replacement, "apply_async", publish_fulfillment)
    enqueue_reserved_resume(uuid.uuid4())
    enqueue_fulfillment(uuid.uuid4())
    assert published == [
        ("resume", reconciliation_queue()),
        ("fulfillment", fulfillment_queue()),
    ]
    assert published[0][1] != published[1][1]


def test_a_retry_outcome_requests_another_lookup():
    seen: dict[str, int] = {}

    def retry(*, countdown: int) -> None:
        seen["countdown"] = countdown
        raise RuntimeError("scheduled")

    result = ReconcileResult(uuid.uuid4(), "retry", "unknown", 30)
    with pytest.raises(RuntimeError, match="scheduled"):
        complete_reconcile_attempt(retry, result)
    assert seen["countdown"] == 30


def test_a_settled_outcome_does_not_schedule_another_lookup():
    def retry(*, countdown: int) -> None:
        raise AssertionError(countdown)

    result = ReconcileResult(uuid.uuid4(), "adopted", "succeeded", None)
    assert complete_reconcile_attempt(retry, result) == "adopted"
