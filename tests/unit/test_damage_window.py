"""Damage-report clock. Timestamps are UTC instants, not calendar days."""

from datetime import UTC, datetime, timedelta

from app.services.messages import (
    damage_not_delivered_message,
    damage_photograph_missed_message,
    damage_photograph_received_message,
    damage_report_recorded_message,
    damage_window_closed_message,
    replacement_approved_message,
    replacement_dispatched_message,
    replacement_fulfillment_failed_message,
    replacement_fulfillment_unknown_message,
    replacement_more_evidence_message,
    replacement_rejected_message,
    replacement_review_started_message,
    replacement_warehouse_accepted_message,
)
from app.services.replacements import photo_is_in_time, report_is_eligible

DELIVERED = datetime(2026, 11, 1, 15, 0, tzinfo=UTC)
SEVEN_DAYS = DELIVERED + timedelta(days=7)


def test_report_at_exactly_seven_days_is_eligible():
    assert report_is_eligible(DELIVERED, SEVEN_DAYS) is True


def test_report_one_second_after_seven_days_is_not_eligible():
    assert report_is_eligible(DELIVERED, SEVEN_DAYS + timedelta(seconds=1)) is False


def test_missing_delivery_is_not_eligible():
    assert report_is_eligible(None, SEVEN_DAYS) is False


def test_photograph_at_exactly_twenty_four_hours_is_in_time():
    assert photo_is_in_time(SEVEN_DAYS, SEVEN_DAYS + timedelta(hours=24)) is True


def test_photograph_after_twenty_four_hours_is_late():
    assert photo_is_in_time(SEVEN_DAYS, SEVEN_DAYS + timedelta(hours=24, seconds=1)) is False


def test_damage_sentences_do_not_promise_a_refund():
    for sentence in (
        damage_report_recorded_message(),
        damage_window_closed_message(),
        damage_not_delivered_message(),
        damage_photograph_received_message(),
        damage_photograph_missed_message(),
    ):
        assert "refund" not in sentence.lower()


def test_replacement_decision_sentences_are_fixed():
    assert replacement_review_started_message() == (
        "A specialist is reviewing your damage photographs. "
        "This is not an approval of a replacement."
    )
    assert replacement_more_evidence_message() == (
        "A specialist asked for more information. The original deadlines have not "
        "changed. This is not an approval of a replacement."
    )
    assert replacement_approved_message() == (
        "A replacement has been requested. It has not shipped. This is not a refund."
    )
    assert replacement_rejected_message() == (
        "A specialist reviewed this damage report and did not approve a replacement."
    )
    assert replacement_warehouse_accepted_message() == (
        "The warehouse has accepted the replacement request. It has not shipped."
    )
    assert replacement_dispatched_message() == "The replacement has been sent."
    assert replacement_fulfillment_failed_message() == (
        "The warehouse could not fulfill this replacement. It has not shipped."
    )
    assert replacement_fulfillment_unknown_message() == (
        "The warehouse request was sent, and the outcome is not confirmed yet. "
        "This is not a shipment confirmation."
    )
