"""Customer-facing sentences tied to a verified state."""


def format_inr(amount_minor: int) -> str:
    """Format integer paise as rupees, for example 249900 -> ₹2,499."""
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise TypeError("amount_minor must be an int number of paise")
    if amount_minor < 0:
        raise ValueError("amount_minor cannot be negative")
    rupees, paise = divmod(amount_minor, 100)
    whole = f"{rupees:,}"
    if paise:
        return f"₹{whole}.{paise:02d}"
    return f"₹{whole}"


def customer_message(
    state: str, *, amount_minor: int | None = None, policy_explanation: str | None = None
) -> str:
    """Return the sentence for a verified state. Status strings stay distinct."""
    if state == "awaiting_approval":
        return "Your refund request is awaiting approval."
    if state in {"submitted", "processing"}:
        return "The payment service accepted your refund request. Processing is still pending."
    if state == "succeeded":
        if amount_minor is None:
            raise ValueError("succeeded message requires amount_minor")
        return f"Your refund of {format_inr(amount_minor)} has been confirmed."
    if state == "unknown":
        return "I couldn't confirm the refund outcome yet. The case is being checked."
    if state == "failed":
        return "The refund could not be completed."
    if state == "escalated":
        return "A support specialist will review your case."
    if state == "rejected":
        return "A reviewer declined this refund request."
    if state == "ineligible":
        if not policy_explanation:
            raise ValueError("ineligible message requires the policy explanation")
        return policy_explanation
    raise ValueError(f"unknown customer state: {state}")


_INELIGIBLE = {
    "not_owner": "This order cannot be refunded for this account.",
    "not_delivered": "This order has not been delivered, so a refund cannot be requested yet.",
    "no_return": "A refund needs a recorded return. This order has no return.",
    "return_window": (
        "The return window is 30 days from delivery. This return was requested after that "
        "window. Policy section: return-window."
    ),
    "return_not_received": "The return has not been received yet, so a refund cannot be requested.",
    "inspection_pending": "Inspection has not passed yet, so a refund cannot be requested.",
    "already_refunded": "A refund for this amount is already reserved, processing, or succeeded.",
    "nothing_to_refund": "There is no refundable balance on this order.",
}


def damage_report_recorded_message() -> str:
    """Fixed sentence after a timely damage report is stored.

    Photographs are not an approval. This sentence does not mention a refund.
    """
    return (
        "Your damage report was recorded. A photograph is required within 24 hours of "
        "this report. This is not an approval of a replacement."
    )


def damage_window_closed_message() -> str:
    """Fixed sentence when the report is later than delivery plus 7 days."""
    return (
        "A damage report must be made within 7 days of delivery. This report was "
        "recorded after that window."
    )


def damage_not_delivered_message() -> str:
    """Fixed sentence when the order has no delivery to measure the window from."""
    return "This order has not been delivered, so a replacement cannot be requested."


def damage_report_exists_message() -> str:
    """Fixed sentence when this order already has a stored damage report."""
    return "A damage report for this order is already recorded."


def damage_photograph_received_message() -> str:
    """Fixed sentence after the first valid photograph is stored.

    More photographs use the same deadline. This sentence does not approve a replacement.
    """
    return (
        "Your photograph was received. You can add another until the same "
        "24-hour deadline. This is not an approval of a replacement."
    )


def damage_photograph_missed_message() -> str:
    """Fixed sentence when the grace period ends with no valid photograph."""
    return (
        "The 24-hour photograph period for this damage report has ended. "
        "No photograph was received, so this report is closed. This is not a replacement."
    )


def damage_photograph_window_closed_message() -> str:
    """Fixed refusal when the grace period has ended and a photograph is already stored."""
    return "The 24-hour photograph period for this damage report has ended."


def replacement_review_started_message() -> str:
    """Fixed headline once a photographed report is waiting for a specialist."""
    return (
        "A specialist is reviewing your damage photographs. "
        "This is not an approval of a replacement."
    )


def replacement_more_evidence_message() -> str:
    """Fixed headline when a specialist asks for more information.

    The photograph deadline and the seven-day window do not move.
    """
    return (
        "A specialist asked for more information. The original deadlines have not "
        "changed. This is not an approval of a replacement."
    )


def replacement_approved_message() -> str:
    """Fixed headline when a replacement is requested. It does not claim shipment."""
    return "A replacement has been requested. It has not shipped. This is not a refund."


def replacement_warehouse_accepted_message() -> str:
    """Fixed headline when the warehouse has the request and has not sent it."""
    return "The warehouse has accepted the replacement request. It has not shipped."


def replacement_dispatched_message() -> str:
    """Fixed headline after the warehouse confirms it sent the replacement."""
    return "The replacement has been sent."


def replacement_fulfillment_failed_message() -> str:
    """Fixed headline when the warehouse refuses the request. Nothing was sent."""
    return "The warehouse could not fulfill this replacement. It has not shipped."


def replacement_fulfillment_unknown_message() -> str:
    """Fixed headline when the warehouse outcome is not confirmed."""
    return (
        "The warehouse request was sent, and the outcome is not confirmed yet. "
        "This is not a shipment confirmation."
    )


def replacement_rejected_message() -> str:
    """Fixed headline when a specialist does not approve a replacement."""
    return "A specialist reviewed this damage report and did not approve a replacement."


def specialist_reviewed_message() -> str:
    """Fixed headline after a specialist closes an escalation.

    The reviewer's note is stored separately. This sentence does not approve a
    refund, a replacement, or any other remedy.
    """
    return "This review did not approve a refund or a replacement."


def ineligible_message(reason: str) -> str:
    """Fixed sentence for an eligibility reason. The reason code comes from Python."""
    text = _INELIGIBLE.get(reason)
    if text is None:
        raise ValueError(f"unknown ineligible reason: {reason}")
    return customer_message("ineligible", policy_explanation=text)


def order_status_message(order_status: str) -> str:
    """Report a stored order status. An unknown status is not turned into a guess."""
    labels = {
        "placed": "The latest order status is placed.",
        "shipped": "The latest order status is shipped.",
        "delivered": "The latest order status is delivered.",
        "cancelled": "The latest order status is cancelled.",
    }
    text = labels.get(order_status)
    if text is None:
        raise ValueError(f"unknown order status: {order_status}")
    return text


def verified_customer_message(
    ticket_status: str,
    refund_status: str | None,
    amount_minor: int | None,
    *,
    proposal_status: str | None = None,
) -> str | None:
    """Sentence for a stored ticket, proposal, or refund. A reserved refund is not called a payment."""
    if refund_status in {"submitted", "processing", "failed", "unknown"}:
        return customer_message(refund_status)
    if refund_status == "succeeded" and amount_minor is not None:
        return customer_message("succeeded", amount_minor=amount_minor)
    if refund_status == "reserved":
        return None
    if proposal_status == "rejected":
        return customer_message("rejected")
    if ticket_status == "awaiting_approval":
        return customer_message("awaiting_approval")
    if ticket_status == "escalated":
        return customer_message("escalated")
    return None
