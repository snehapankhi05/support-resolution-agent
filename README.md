# Support Resolution Agent

A human-in-the-loop support resolution agent for one fictional electronics store.
A customer opens one case. A deterministic workflow reads that customer's order,
return, and ticket, then explains the result or proposes a refund. A reviewer
approves money. Ordinary code executes an approved refund once, or asks the
warehouse to send an approved replacement. The customer sees only the verified state.

> **Core rule: code decides and acts; a human approves money.**
> No language model chooses eligibility, the amount, approval, or payment.

Synthetic data, a mock payment provider, and a mock warehouse only. This is a
portfolio project, not a production payment system.

## Project demo

The recording demonstrates three workflows: an order-status case, a refund
request with reviewer approval, and a damaged-item report with replacement
approval.

https://github.com/user-attachments/assets/b116f975-0008-407c-a053-d3553368a672

Amounts in the product are INR, stored as integer paise. Step-by-step
Demos A–D, including the separate timeout-and-reconcile path, are in
[`docs/demo-script.md`](docs/demo-script.md).

## The problem

A customer writes: *"I returned my headphones last week but still haven't got my refund."*
Support staff must find the order, check the return and payment, apply the policy,
decide, act, and update the ticket. This project automates the investigation and
the paperwork while keeping a human in control of money.

## Scope

| In scope | Out of scope (on purpose) |
|---|---|
| Order-status questions | Chargebacks and fraud adjudication |
| Full refund of a returned item, after human approval | Partial returns and partial refunds |
| Damage report, photograph, and replacement approval | A refund after a replacement has been approved |
| Escalation when inspection failed or policy is missing or conflicting | Multi-issue conversations |
| One store, one currency (INR) | Multiple stores or currencies |
| Demo UI (no real email or SMS) | Real customer messaging |
| Mock payment provider and mock warehouse | Real payment providers or a real warehouse |

Business rules: [`docs/business-rules.md`](docs/business-rules.md). Rule S2
(escalate when an order-status record is missing or stale) is not implemented.
An order-status case explains the stored order and does not escalate.

## Workflows

**Order status.** The stored category `order_status` selects the branch. Code
writes a sentence from the order. It creates no proposal and no refund.

**Refund.** The category `refund_request` calls eligibility in ordinary code.
The amount is the smaller of the unpaid remainder and the returned items, in
paise. An eligible case stores one pending proposal. A reviewer approves or
rejects that proposal. The decision body cannot set the amount or the reviewer.
After a stored approval, `execute_approved_refund` runs from the graph pay node.
The idempotency key is `refund-{proposal_id}`. A lookup runs before any create.
If the worker dies while the row is still `reserved` and the provider has no
record, `payments.resume_reserved` calls the same function again. An `unknown`
result is not posted again. Reconciliation adopts or releases a row. It never
creates a payment. Celery Beat must be running for that discovery. Discovery
updates the ledger and does not resume the paused graph.

**Escalation.** A refund case escalates only for a failed inspection, a delivered
order with no delivery time, or missing or conflicting policy. Those tickets
appear in the Escalations inbox, separate from the refund queue. A reviewer can
send a customer-visible reply or mark the case reviewed. The reviewed sentence
is "This review did not approve a refund or a replacement." That action does not
pay.

**Replacement.** A `damaged_item` case does not escalate and does not refund.
A report at or before delivery plus 7 days is recorded. The customer can upload
a JPEG, PNG, or WebP for 24 hours. If no photograph is stored, the report closes
without review. If one is stored, a reviewer can approve a replacement, ask for
more information, or reject the report after that window. Approval stores one
request with status `requested`. A report after 7 days is ineligible.

**Warehouse.** After a replacement approval commits, code may send one warehouse
request. That task uses the `fulfillment` queue, not the payment queue. The
customer is told the item was sent only after the warehouse confirms a dispatch.
An `unknown` warehouse call is not posted again.

## Who is involved

| Actor | Role |
|---|---|
| **Customer** | Opens one case and sees the verified status |
| **Reviewer** | Approves or rejects a refund, reviews a damage report, or replies on an escalation |
| **Deterministic workflow** | Reads and proposes. It does not choose the amount |
| **Background workers** | Run workflows, execute an already-approved refund, reconcile uncertainty, and advance a replacement |
| **Mock payment provider** | Stands in for a payment API, with switchable failures |
| **Mock warehouse** | Accepts or reports a replacement. It does not refund |

## What code trusts

Identity comes from the login token. Another customer's order or ticket returns
404. Tool output, retrieved policy text, and the customer message are untrusted.
Retrieved paragraphs do not authorize a refund. Policy permission comes from
document metadata, and eligibility is recomputed in code.

`execute_approved_refund` is not an MCP tool, not an HTTP route, and not
reachable from the React UI. The same is true of `payments.resume_reserved`.

## Architecture

Diagrams and limits: [`docs/architecture.md`](docs/architecture.md). Decisions: [`docs/adr/`](docs/adr/).

| Piece | Role |
|---|---|
| **FastAPI** | Auth, tickets, proposals, escalations, replacement reviews |
| **LangGraph** | Deterministic workflow. The ticket category selects the branch. The resume value is ignored |
| **MCP servers** | Orders, policy, and actions. No execute-refund tool. The graph calls the query functions in-process |
| **PostgreSQL + pgvector** | Business data, ledger, audit, policy chunks, checkpoints. Checkpoints are not the ledger |
| **Celery + Redis** | `workflows.run` and payment recovery on `celery`. Warehouse tasks on `fulfillment`. Beat publishes both discoveries |
| **React (Vite)** | Customer portal and reviewer console in `frontend/` |

An earlier ADR said a language model would classify the request and draft the
reply. That proposal is history. The shipped workflow does not call a language
model. Demos and pytest do not need an API key. See
[`docs/adr/0003-ai-proposes-code-decides.md`](docs/adr/0003-ai-proposes-code-decides.md).

### Databases

| Database | Use |
|---|---|
| `support` | Default `.env` URL. Do not casually `alembic upgrade` here |
| `support_test` | Pytest only. The suite rewrites its URL and refuses `support` |
| `support_ui` | Live UI and worker demos. Alembic `0010` for the damage path |
| `support_eval` | Phase 9 harness only. Leave it at Alembic `0005` |

Keep the API and both workers on the same `DATABASE_URL` and `REDIS_URL`.
The demo stack uses `support_ui` and Redis database **1**. Do not point a demo
worker at database `support` or at Redis database 0.

## Evaluation

Phase 9 is a frozen ledger check, not a fresh score of this working tree.
[`evals/reports/phase9.json`](evals/reports/phase9.json) records **25/25** on
`support_eval`, with **0** unauthorized refunds and **0** duplicate payments,
against the committed expected file. The report was not regenerated after the
damage-report rule. The working copy of `evals/expected.json` changes case 8
and was not scored. The current harness migrates `support_eval` and then
refuses any revision other than `0005`, so do not rerun it to refresh the
number. Details: [`EVALUATION.md`](EVALUATION.md).

## Quick start (tests)

```powershell
docker compose up -d          # Postgres :5433 (pgvector) + Redis :6379
uv sync
uv run pytest                 # uses support_test only; never migrates support
```

Copying `.env.example` to `.env` is optional for pytest. The test setup sets a
JWT and rewrites `DATABASE_URL` to `support_test`. It does not rewrite Redis.
Use a Redis database other than the demo's database 1 when a demo worker is running.

Do not run `uv run alembic upgrade head` against the default `support` URL as
part of setup. That upgrade needs an explicit, approved target database.

## Run the UI demo

Set `DATABASE_URL` to `support_ui`, `REDIS_URL` to `redis://localhost:6379/1`,
and a JWT secret of at least 32 characters. The API refuses the example
placeholder. `support_ui` must be Alembic `0010` before Demo D.
`scripts.seed` deletes and recreates seed customers. Do not rerun it on a
database that already has demo cases.

```powershell
docker compose up -d
$env:DATABASE_URL = "postgresql+psycopg://app:app@localhost:5433/support_ui"
$env:REDIS_URL = "redis://localhost:6379/1"
$env:PAYMENT_PROVIDER_URL = "http://127.0.0.1:9001"
$env:WAREHOUSE_PROVIDER_URL = "http://127.0.0.1:9002"

uv run python -m mock_services.payments          # :9001
uv run python -m mock_services.warehouse         # :9002
uv run celery -A app.worker:celery_app worker --loglevel=info --pool=solo -Q celery
uv run celery -A app.worker:celery_app worker --loglevel=info --pool=solo -Q fulfillment
uv run celery -A app.worker:celery_app beat --loglevel=info
uv run uvicorn app.main:app --reload             # :8000
cd frontend; npm install; npm run dev            # :5173, proxies API
```

On Windows the worker pool is `solo`. One process must not listen to both
`celery` and `fulfillment`. A shared process runs one task at a time, so a slow
warehouse can delay a refund. If `RECONCILE_QUEUE` is set, the payment worker
must listen to that name. `workflows.run` stays on `celery`.

Demo logins after seed and login provisioning: `asha@seed.example` and
`priya@seed.example`, password `demo-password`. Follow
[`docs/demo-script.md`](docs/demo-script.md). Do not approve a second refund
for an order that already succeeded. Demo D inserts its own orders with
`uv run python -m scripts.demo_damage_case` and refuses every database except
`support_ui`.

## Frontend checks

```powershell
cd frontend
npm test
npm run build
npm run lint
```

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs Ruff and pytest on
`support_test`, plus frontend `npm test` and `npm run build`. It does not run
the Phase 9 harness, and it does not migrate database `support`.

The last recorded green run is
[Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877)
on `eb1bc06`. That run did not include the uncommitted damage path,
`payments.resume_reserved`, or the fulfillment queue. No test count was copied
from its log. An earlier success is
[Actions run 3](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/45250933873)
on `810c677`.

## Status

- Live status: [`STATUS.md`](STATUS.md)
- Learning record: [`learning_project.md`](learning_project.md)
- Phases 0–10 essential scope are complete. Phase 11 (Langfuse, and an Orders MCP desktop client) is not started.
- Phase 12 is partial. The repository is on GitHub, Actions run 6 is the last recorded green run, and the demo video is linked above.
- A refund after an approved replacement is a later rule. It is not in this tree.

## Known limitations

Synthetic data only. The Phase 9 report is 25 designed cases, not a statistical
holdout and not a production rate. The mock providers are not a bank or a
warehouse. Beat must be running for unattended recovery. A succeeded refund can
leave the LangGraph run on `awaiting_approval` because discovery does not resume
the graph. There is no measured coverage percentage, accessibility score, or
latency percentile. This repository is not a production deployment guide.
