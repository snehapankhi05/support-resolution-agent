# Business rules v1 (synthetic)

These invented rules drive both the policy documents (what the AI retrieves) and the
deterministic eligibility code (what actually decides). The AI may *quote* them; only code
*enforces* them. All money is stored in integer minor units (paise).

## Refund eligibility
| # | Rule |
|---|---|
| R1 | A refund is possible only for a **delivered** order owned by the requesting customer. |
| R2 | The customer must start the return within **30 days of delivery**. |
| R3 | The return must be **received** by the warehouse **and** inspection must be **passed**. |
| R4 | Refund amount = the paid amount of the returned items. Never more than `paid - already committed refunds`. |
| R5 | An order with a refund already **reserved, processing or succeeded** for the same amount is **not** refunded again; the system reports the existing refund's status instead. |
| R6 | **Every** refund requires approval by a reviewer. Approvals expire after **24 hours**. |
| R7 | If inspection **failed**, no refund is proposed; the case is escalated to a human. |
| R8 | If no applicable policy can be found, or policy evidence conflicts, the case is **escalated**. |

## Order status
| # | Rule |
|---|---|
| S1 | Report only the latest status returned by the shipping record; never guess a delivery date. |
| S2 | If the record is missing or stale, say so and escalate rather than infer. |

## Customer message by real state
| System state | What the customer is told |
|---|---|
| Proposal pending approval | "Your refund request is awaiting approval." |
| Refund submitted or processing at provider | "The payment service accepted your refund request. Processing is still pending." |
| Refund succeeded (provider confirmed) | "Your refund of ₹X has been confirmed." |
| Outcome uncertain (`unknown`) | "I couldn't confirm the refund outcome yet. The case is being checked." |
| Ineligible | The applicable policy, in plain words, with its citation. |
| Escalated | "A support specialist will review your case." |
| Specialist review closed | "This review did not approve a refund or a replacement." |
| Damage report recorded | "Your damage report was recorded. A photograph is required within 24 hours of this report. This is not an approval of a replacement." |
| Damage report too late | "A damage report must be made within 7 days of delivery. This report was recorded after that window." |
| Damage report before delivery | "This order has not been delivered, so a replacement cannot be requested." |
| Damage photograph received | "Your photograph was received. You can add another until the same 24-hour deadline. This is not an approval of a replacement." |
| Damage photograph missed | "The 24-hour photograph period for this damage report has ended. No photograph was received, so this report is closed. This is not a replacement." |
| Replacement review started | "A specialist is reviewing your damage photographs. This is not an approval of a replacement." |
| Replacement more information | "A specialist asked for more information. The original deadlines have not changed. This is not an approval of a replacement." |
| Replacement requested | "A replacement has been requested. It has not shipped. This is not a refund." |
| Warehouse accepted | "The warehouse has accepted the replacement request. It has not shipped." |
| Replacement sent | "The replacement has been sent." |
| Warehouse refused | "The warehouse could not fulfill this replacement. It has not shipped." |
| Warehouse outcome unknown | "The warehouse request was sent, and the outcome is not confirmed yet. This is not a shipment confirmation." |
| Replacement not approved | "A specialist reviewed this damage report and did not approve a replacement." |

A specialist reply is a separate customer-visible message. It is not the status sentence, and it does not approve a refund, a replacement, or any other remedy. The reply does not promise a response time.

## Damage reports

A damage report is not a refund. The report time is the ticket's stored UTC `created_at`. It is eligible when that time is less than or equal to `delivered_at + 7 days`. The instant seven days later is still eligible. One second later is not. A missing delivery time does not open a report.

A timely report is stored as `awaiting_photos` and does not create a proposal or a refund. The customer has 24 hours after the recorded report time to supply a photograph. The instant 24 hours later is still accepted. One second later is not. Uploading does not move `reported_at` or extend the seven-day window. A JPEG, PNG, or WebP of at most 5 MB is accepted, and a report can hold at most five. Any other file is refused and creates no photograph row. The same bytes sent again do not create a second row. If no valid photograph is stored by the deadline, the report becomes `expired`, the ticket is resolved, and the case does not enter specialist review. A later upload does not reopen it. A second report for the same order keeps the first timestamp.

When the 24-hour window has ended and at least one photograph is stored, the report becomes `ready_for_review`. That happens when the customer opens the case or a reviewer opens the replacement queue. A reviewer or admin may approve a replacement, ask for more information, or reject the report. The specialist's note is stored separately from the headline. Approval creates one replacement request with status `requested`. It does not create a proposal or refund the order. Asking for more information does not move `reported_at`, does not extend either deadline, and does not reopen uploads. Approve and reject are final. The same idempotency key returns the stored decision.

After that approval commits, code may send the request to the warehouse. The request row stays `requested`. A separate fulfillment row is `pending`, `accepted`, `dispatched`, `failed`, or `unknown`. The customer is told the item was sent only when the warehouse confirms `dispatched`. `accepted` means the warehouse has the request and has not sent it. A timeout becomes `unknown` and is looked up again; it is not posted a second time. An HTTP 500 before the warehouse stores the attempt stays `pending`, so a later attempt may post once. The customer cannot start or confirm fulfillment.

`submitted`, `processing`, `succeeded`, `failed` and `unknown` are always kept distinct.
