# Three-minute demo script (Phase 12)

Synthetic data only. Amounts are INR; storage is integer paise. Prefer database
**`support_ui`**, mock payments on `:9001` (Demos A–C), mock warehouse on `:9002` (Demo D),
Two Celery workers and Beat for Demo C and Demo D, API `:8000`, Vite `:5173`. Keep the API and both workers on
the **same** `DATABASE_URL` and `REDIS_URL`. Use Redis DB **1** for this stack. The payment worker listens to `celery`. The warehouse worker listens to `fulfillment`. A solo process that listens to both can let a slow warehouse delay a refund.

Logical seed mapping (not literal `ORD-*` ids — use the UI order list):

| Demo label | Customer | Product cue | Seed shape |
|---|---|---|---|
| ORD-1001 style | Asha (`asha@seed.example`) | Headphones ₹2,499 | Eligible return when not already refunded |
| ORD-1002 style | Rohan (`rohan@seed.example`) | Smart watch ₹8,999 | Too old / no return → blocked |
| ORD-1003 style | Meera (`meera@seed.example`) | Keyboard ₹1,299 | Eligible; use timeout mode for Demo C |

Password for provisioned seed logins: `demo-password`. Reviewer: `priya@seed.example`.

---

## Demo A — Approved refund

**Expect:** one `succeeded` refund, customer message with confirmed amount, no second provider create.

1. Start mock payments (normal mode), worker, API, Vite.
2. Log in as **Asha** → **New case** → pick the eligible headphones order → category
   **Refund request** → submit.
3. Case page: wait until message shows awaiting approval (or equivalent verified sentence).
4. Log out → log in as **Priya** → **Queue** → open the proposal.
5. Confirm **Evidence** (amount/order/hash) is separate from **Customer context**.
6. **Approve**. If 503 enqueue-failed appears, use **Retry resume** (same decision).
7. As Asha, open the case: message should confirm the refund; badges show succeeded/resolved.

**Ledger check (optional SQL):** one `refund_operations` row for that proposal,
`status = succeeded`, `refund_committed_minor` matches reserved paise.

---

## Demo B — Blocked request

**Expect:** **0** refund operations, **0** provider creates, honest refusal/escalation message.

1. Log in as **Rohan** → new **Refund request** on the smart-watch / too-old order.
2. Wait for the verified message (no return / outside window — wording from code).
3. Confirm reviewer queue has **no** payable proposal for this ticket (or none pending for pay).

---

## Demo C — Timeout then adopt one refund

**Expect:** exactly **one** provider refund record and one ledger row ending `succeeded`
after reconcile; customer may briefly see “couldn’t confirm”.

1. Point the mock provider at **timeout-after-accept** (or the project’s equivalent control
   mode — see `mock_services/payments`).
2. As **Meera** (or another eligible order), submit a refund request; as **Priya**, approve.
3. Observe ledger/refund status `unknown` (or reserved with uncertain outcome) and the
   cautious customer sentence.
4. Ensure **Celery Beat** (or publish `payments.discover` / reconcile) is running so adoption
   can run without a second POST.
5. After reconcile: one provider record, one `succeeded` operation, customer message updates
   to the confirmed amount. Restarting the worker mid-flight must not create a second refund.

---

## Demo D — Damage report, review, and warehouse acceptance

**Expect:** the new open-window order can receive a photograph and is not in the
review queue yet. The prepared desk-lamp case can be approved. The customer then
sees “The warehouse has accepted the replacement request. It has not shipped.”
No refund row is created. The mock stays in `accepted` mode, so this demo does
not show the sent sentence.

`support_ui` must be Alembic `0010`. Insert the two orders without touching the
older ones:

```powershell
$env:DATABASE_URL = 'postgresql+psycopg://app:app@localhost:5433/support_ui'
uv run python -m scripts.demo_damage_case
```

The script refuses every database except `support_ui`. A second run inserts nothing.
It also inserts three orders with no tickets: **Demo photo frame**, **Demo photo album**,
and **Demo photo light**. Each was delivered within the last three days. Use one of
those for a fresh photograph upload. Do not file another damage report on the desk
fan or the desk lamp.

1. Start the warehouse mock on `:9002` and leave its mode at `accepted`. Start the
   API and Celery worker on `support_ui` and Redis DB 1. The payment mock is not
   required for this demo.
2. Log in as **Asha**. On **Demo desk fan** (delivered one day ago), open a
   **Damaged item** case and upload a JPEG or PNG. The sentence says the
   photograph was received. This is not an approval.
3. Log in as **Priya** → **Replacements**. The desk-fan case is absent. **Demo desk
   lamp** is listed, because its report is already 25 hours old and has a photograph.
4. Approve it with a note. There is no ship button. The request stays `requested`.
5. As Asha, open the desk-lamp case. The sentence says the warehouse accepted the
   request and it has not shipped.

A same-day filing cannot reach review until 24 hours after the report. Changing
the warehouse mode after the first post does not change that stored attempt.

## Recording notes

- OBS/Loom optional; this file is the source of truth in the repo.
- Do not run Beat or the Phase 9 harness against `support` or the shared `support_test` ledger
  used by concurrent pytest.
- Never expose `execute_approved_refund` through MCP or the UI.
