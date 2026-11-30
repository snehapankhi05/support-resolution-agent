# Learning project

This is the standing record of the project, what the code actually does, and the remaining roadmap. The chronological notes stay in `docs/PROJECT_LEARNING_LOG.md`. Early sections of that log describe the project as it was at the time. Where they disagree with this file, this file is the later review.

Rewritten against the code on 21 November 2026. No application code, tests, migrations, or databases were changed for this rewrite.

Learning step numbers and implementation phase numbers are different series. Steps 0–6 are the original learning steps and are complete. Steps 7 and 8 in the original plan were the workflow and the human approval. Those were built as implementation Phases 0–6, together with the payment-response check, `POST /runs`, checkpoints, and safe resume. Original Steps 9–12 map to Phases 7–12 below. Phases 0–10 essential scope are complete. Phase 7 still has four operational limitations. Phase 9 scored 25/25 on database `support_eval`. Phase 11 is not started. Phase 12 is partial. The repository is on GitHub, and `origin/main` is `f6bcfca`. [Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877) on `eb1bc06` remains the last recorded green run. Actions run 3 on 25 November 2026 remains an earlier green result. The accepted damage path is local and uncommitted. `support_ui` is Alembic `0010` for that demo. `support` stays on `0006`. `support_eval` stays on `0005`. `support_test` is `0010`. The demo video is linked from README.md.

The 30 November 2026 record at the end of this file is the current description. The 29 November audit remains a dated review. Its **226 passed** figure is older than the 30 November **235 passed** suite. The Phase 9 **25/25** named in this opening is the frozen report on `support_eval`. It is not a fresh run of the current working tree.

## What this project is

An approval-gated support workflow for one fictional electronics store. A customer opens a ticket. A deterministic workflow reads the order, the return, and the refund state. Python decides eligibility and the amount in integer paise. The workflow may store one refund proposal. A human reviewer approves or rejects that proposal. Ordinary Python then reserves the paise, looks up `refund-{proposal_id}`, and posts only when the provider has no record and the stored approval still matches. The customer is told the verified status.

The financial ledger is Postgres: `orders.refund_committed_minor` and `refund_operations`. LangGraph checkpoints live in schema `langgraph` and store only where the workflow paused. Policy citations do not authorize a refund. The three MCP servers can read orders and returns, search policy, and store a proposal. They cannot approve or pay. `execute_approved_refund` is not an HTTP route and not an MCP tool. The payment provider is a local mock.

There is one graph and no model on the payment path. ADR 0003 keeps the rule that code decides the amount, ownership, eligibility, approval, and payment. Its earlier proposal, that an LLM would classify the request and draft the reply, is recorded as history. The running workflow does not classify, choose an amount, approve, or pay.

## How the pieces connect

- **Postgres.** Business tables, the refund ledger, audit events, and policy chunks. `policy_chunks.embedding` is `vector(384)`. Migrations: `0001` schema, `0002` login accounts, `0003` one pending proposal per run and action, `0004` one active run per ticket, `0005` nullable `tickets.resolution_message`, `0006` `escalation_messages`, `0007` `replacement_reports`, `0008` `replacement_photographs`, `0009` replacement review decisions, `0010` `replacement_fulfillments`. Pytest applies that chain only to `support_test` and refuses database `support`. A read during the Phase 8 implementation showed `support_test` on Alembic `0005`. The earlier same-day read showed `support` on Alembic `0002` with no checkpoint tables. This Phase 8 record did not query either database. A later read shows `support` at `0006`, `support_ui` at `0010`, `support_eval` at `0005`, and `support_test` at `0010`.
- **Eligibility.** `evaluate_refund_eligibility` enforces delivery, ownership, the 30-day window, a received and passed return, and the refundable balance. It does not read the database.
- **Policy permission.** `current_refund_policy` uses metadata from documents effective today. Only `applies_to=refund` and `effect=allow` permits a proposal. Chunk text is not an input. `search_policy` returns citations and does not set permission.
- **Workflow.** `app/workflows/support_graph.py` is one `StateGraph`. The ticket category selects the branch. `order_status` explains and does not propose. `damaged_item` records a replacement report from the ticket timestamp, or an ineligible window result, and does not propose a refund. A timely report accepts a JPEG, PNG, or WebP until 24 hours after `reported_at`. No valid photograph by that time closes the report without escalation. A photograph after that window can be approved as a replacement request, sent back for more information, or rejected. Approval stores status `requested` and does not refund. After that approval, `fulfillment.advance` may ask the warehouse to send the replacement, and only a confirmed dispatch says it was sent. `refund_request` calls `create_refund_proposal` in-process. The graph does not call the MCP servers and does not store citations on the proposal. `interrupt()` pauses. The value passed to `Command(resume=...)` is discarded.
- **Human in the loop.** A person decides a pending refund proposal: `POST /proposals/{id}/decision` is `approve` or `reject`, then code calls `execute_approved_refund` after the stored approval. Failed inspection, missing delivery, and missing or conflicting policy set the ticket and the run to `escalated`, store “A support specialist will review your case.”, and create no proposal. A `damaged_item` report at or before delivery plus 7 days can receive a photograph until 24 hours after the report. If none is stored, the report closes and is not escalated. If a photograph is stored after that window, reviewers and admins decide it at `GET /replacement-reviews`: approve a request with status `requested`, ask for more information, or reject it. That approval does not call `execute_approved_refund`. After it commits, code may ask the warehouse to send the replacement. The customer is told it was sent only when the warehouse confirms a dispatch. More information does not extend either deadline. A later report is ineligible. Neither creates a refund. Reviewers and admins list escalated tickets with `GET /escalations`. The page shows category, catalog product name, the stored sentence, and the customer summary as untrusted description. A reviewer can post a customer-visible reply or mark the case reviewed. Review stores the note in `escalation_messages` and sets the headline to “This review did not approve a refund or a replacement.” It does not approve, reject, or call `execute_approved_refund`. Priya cannot open `GET /tickets` (403). The reviewer queue lists only `pending_approval` refund proposals. Ineligible cases that do not escalate (not delivered, return not received, outside the window, already refunded) also create no proposal and no staff task. Do not put escalated tickets on the refund queue: they have no approved amount.
- **Runs.** `POST /runs` stores one `running` row for the caller's ticket and enqueues Celery task `workflows.run` with the run id. A second call returns the active run.
- **Approval.** `POST /proposals/{id}/decision` accepts only `approve` or `reject`. The staff id comes from the token's database row. After the commit, the same run id is queued. A duplicate decision is 409. While the run is still `awaiting_approval`, that 409 queues the run again. The worker resumes only when the proposal and `approvals` rows agree.
- **Execution.** Reserve with `SELECT … FOR UPDATE`, commit, look up the idempotency key, then POST. A provider POST is accepted only when the body repeats the reserved amount and order. A timeout or a mismatched body becomes `unknown` and keeps the reserved paise. Execution does not release `unknown` on a confirmed 404.
- **Reconciliation.** `reconcile_operation` looks up the stored key and never calls `create_refund`. A matching record is copied onto `reserved`, `unknown`, `submitted`, or `processing`. A mismatched amount or order is left unchanged. An `unknown` row becomes `failed` and its reservation is released only after a confirmed 404 and a two-minute age. `reserved`, `submitted`, and `processing` keep their reservation when the provider has no record.
- **Recovery.** Saving an open refund status publishes `payments.reconcile` after the commit. A broker failure writes `refund_reconcile_enqueue_failed` and leaves the row open. `payments.discover` and every worker pass scan `reserved`, `unknown`, `submitted`, and `processing`, then publish those ids again. A matching provider record is copied onto a `reserved` row. A 404 does not release that reservation and does not POST. `retry_failed_ticket_updates` resolves a ticket only when `ticket_update_failed` is newer than any `ticket_update_retried` audit for that proposal. It does not call the provider.
- **Customer text.** A refund sentence comes from the refund row. Ineligible, order-status, rejected, and escalated sentences are the code text stored in `tickets.resolution_message`. Specialist replies and the closing note are separate `escalation_messages` rows. `GET /tickets` uses the refund row when one exists, and otherwise uses the stored sentence, and includes those messages without a staff id. The customer summary is not the sentence.
- **Product names.** `product_names` on customer orders, customer tickets, and reviewer proposals is display text loaded from `order_items.product_name`. It is not read by eligibility, not stored in the proposal payload, and not part of the approval hash. The customer summary is not a product name. Seed indexes 0–2 stay Headphones, Smart watch, and Keyboard. Indexes 3–29 use `DISPLAY_NAMES` in `scripts/seed.py` (`sku-3` Desk lamp through `sku-29` Mini projector). On 22 November 2026 those 27 `support_ui` rows were renamed in place. Product ids, prices, orders, cases, and refund rows were not rewritten. Running `scripts.seed` still deletes and recreates seed customers and their business rows.

## Step 6 — Policy RAG

Retrieval and permission are different jobs. A nearest paragraph is a citation. It is not evidence that a refund is allowed. The approval is bound to `policy_effect` and to the list of effective policy versions.

`policies/refund_policy_v1.md` explains the rules. `policies/refund_policy_v1.json` sets `policy_key`, version, dates, `applies_to=refund`, `effect=allow`, and `return_window_days=30`. Ingest checks that window against `RETURN_WINDOW`. Documents count only when `effective_from` is today or earlier and `effective_to` is empty or still ahead. The same version is not rewritten. Citation text is not in the hash.

- Model: `BAAI/bge-small-en-v1.5` through `fastembed`, 384 dimensions.
- Tests use `StubEmbedder` and do not download weights.
- Live search is lexical unless `POLICY_EMBEDDINGS=1`.
- Fusion is reciprocal rank fusion, `1 / (60 + rank)`. There is no similarity cutoff, no BM25 extension, and no cross-encoder.

Live evaluation on 21 November 2026, `POLICY_EMBEDDINGS=1`, database `support_test` only. Ingest inserted 8 chunks. The second run was `already_present`. The expired version 99 was absent from the decision and from every citation.

| Group | Queries | Hit@1 | Hit@3 | Hit@5 |
|---|---|---|---|---|
| Exact wording | 10 | 10 | 10 | 10 |
| Paraphrase | 14 | 11 | 13 | 13 |
| Outdated wording, expecting the current 30-day section | 2 | 2 | 2 | 2 |
| Together | 26 | 23 | 25 | 25 |

That is Hit@1 23/26, Hit@3 25/26, Hit@5 25/26. MRR on those 26 queries was 0.923. “I returned the headphones last week and want my money back” did not return `return-window` in the top five. Five unrelated questions each received some current section. None received the expired section. The evaluation rows were deleted.

The full suite recorded at the end of Step 6 was **119 passed**. After Phase 7 it was **164 passed**. After Phase 8, on 21 November 2026, `uv run pytest -q` recorded **167 passed** in 218.82 seconds on `support_test`. A later full suite on 28 November 2026 recorded **172 passed**.

## Completed learning steps and phases

| Learning step | Implementation | Evidence in the repository |
|---|---|---|
| 0 Scope | Docs, ADRs, agent rules | `docs/`, `AGENTS.md`, `.cursor/rules/` |
| 1 Foundation | Postgres on host port 5433, Redis, Alembic `0001` | `docker-compose.yml`, `migrations/versions/0001_initial_schema.py` |
| 2 Deterministic core | Models, seed, eligibility, reserve-then-call | `app/services/eligibility.py`, `app/services/refunds.py` |
| 3 Mock provider | Lookup before POST, adopt a match, `unknown` keeps the reservation on the execution path | `mock_services/payments/`, `app/services/payments.py` |
| 4 API and login | Argon2, JWT, own orders and tickets, 404 for someone else's rows, staff 403 on customer routes | `app/api/auth.py`, `app/api/customer.py` |
| 5 MCP | Orders, policy, and actions on `127.0.0.1` ports 8101–8103. No `customer_id` in tool schemas. No execute tool | `app/mcp_servers/` |
| 6 Policy RAG | Effective-dated retrieval, RRF. Library ingest refuses `support`. CLI allows `support_test` and `support_ui`, refuses `support` and `support_eval` | `app/services/retrieval.py`, `scripts/ingest_policies.py` |
| 7 and 8, built as Phases 0–6 | See the phase table below | Workflow, approval route, worker, reconciler |

### Phases 0–6

These are complete. Do not rebuild them.

| Phase | What is in the code | Tests that exercise it |
|---|---|---|
| 0 | `docs/architecture.md` describes the one graph, the ledger, and the reconciler | Documentation only |
| 1 | A provider POST is accepted only when the body repeats the reserved amount and order. A mismatch becomes `unknown` and keeps the reservation | `tests/unit/test_payments.py`, `tests/integration/test_refund_safety_gaps.py` |
| 2 | Deterministic graph. Category comes from the ticket. Resume value is ignored | `tests/integration/test_support_graph.py` |
| 3 | `POST /runs` and migration `0004`, one active run per ticket | `tests/integration/test_runs.py`, `tests/integration/test_schema_guards.py` |
| 4 | Celery task `workflows.run`. `PostgresSaver` uses schema `langgraph` and refuses database `support` | `tests/integration/test_worker.py`, `tests/unit/test_checkpoints.py`. Queue publish is mocked. A live worker was not part of this phase |
| 5 | After a committed decision, the run id is queued. Resume reads `approvals`. Rejection pays nothing. A second task does not pay again | `tests/integration/test_proposal_decisions.py`, `tests/integration/test_worker.py` |
| 6 | `payments.reconcile` looks up the stored key and does not POST. Match is copied. Aged `unknown` plus a confirmed 404 becomes `failed`. `submitted` and `processing` keep a reservation on a 404 | `tests/integration/test_reconciliation.py` |

## Phase 7 — complete, this is original Step 9

Original Step 9 is workers and recovery. The completion criterion is: a timeout followed by a restart produces no second refund. That case is now an automated test on `support_test`.

Completed on 21 November 2026. `uv run pytest -q` recorded **164 passed** in 193.16 seconds. Nothing was written to database `support`.

What this phase added:

- Celery tasks `workflows.run`, `payments.reconcile`, and `payments.discover`. Each argument is an id. The worker reads amounts and approvals from Postgres.
- After an open refund status commits, the code publishes `payments.reconcile`. A broker failure writes `refund_reconcile_enqueue_failed` and leaves the row open. The next ledger scan publishes it again (`tests/integration/test_recovery.py`).
- Celery Beat entry `discover-open-refunds` publishes `payments.discover` every 60 seconds on queue `celery`. `RECONCILE_DISCOVER_SECONDS` must be greater than zero. `RECONCILE_QUEUE` changes the queue. Both are read when the Celery app is imported. The schedule carries no amount and no approval. `test_beat_discovers_an_open_refund_without_a_manual_publish` starts Beat and a worker and does not publish the discover task itself.
- `payments.discover` retries the ticket write, then scans `reserved`, `unknown`, `submitted`, and `processing`. `payments.reconcile` only looks up the stored key. A matching provider record is copied onto those statuses. A confirmed 404 releases paise only for an aged `unknown` row. `reserved`, `submitted`, and `processing` keep the reservation.
- A real worker adopts one seeded provider refund without a second POST (`test_a_celery_worker_adopts_a_provider_record_without_reposting`).
- `test_a_killed_worker_is_adopted_by_scheduled_discovery` runs `workflows.run` with the mock `timeout_after_accept` mode. The provider stores one refund. The worker process is killed while the ledger is still `reserved`. Beat then publishes discovery, and the restarted worker adopts that same row. The provider stays at one create, one `refund_operations` row remains, and the committed paise stay at the reserved amount.
- The same crash inside one process is adopted by the next `execute_workflow` (`tests/integration/test_worker.py`). Two in-process workers resuming one approved thread produce one provider call and one `succeeded` row.
- `test_celery_workflows_run_finishes_an_order_status_thread` publishes `workflows.run` with only the run id. A live worker finishes that order-status thread and creates no proposal.
- `retry_failed_ticket_updates` resolves a ticket only when `ticket_update_failed` is newer than any `ticket_update_retried` audit for that proposal. A second pass does not write another retry. It does not call the provider or change paise. A ticket set back to `open` after that retry stays open (`tests/integration/test_recovery.py`).
- Audit events include `refund_provider_result`, `refund_reconcile_absent`, `refund_reconcile_lookup_failed`, `refund_reconcile_enqueue_failed`, `refund_payload_conflict`, `ticket_update_failed`, and `ticket_update_retried`.

Four operational limitations remain:

1. Celery Beat publishes `payments.discover` every 60 seconds only while a Beat process is running. The API does not start that process.
2. Discovery adopts the ledger row. It does not resume the LangGraph thread, so the run can stay `awaiting_approval` after the refund is `succeeded`.
3. A `reserved` row with a confirmed 404 stays reserved. Discovery does not POST it. A worker that dies before the provider accepts still needs a later `workflows.run` to submit that reservation.
4. There is no staff API that reopens a ticket. The reopen test writes `open` in `support_test`.

On 30 November 2026, item 3 changed. `payments.discover` publishes `payments.resume_reserved` for each `reserved` proposal. That task calls `execute_approved_refund`. Reconciliation still does not POST. An `unknown` refund is still not sent again. A confirmed 404 on a `reserved` row can now send once, using the stored key, while the approval still matches.

## Numbering

| Original learning step | Implementation phase | State |
|---|---|---|
| 0–6 | Built before the phase sequence | Complete |
| 7 Workflow and 8 Human approval | Phases 0–6 | Complete. Do not rebuild |
| 9 Workers and recovery | Phase 7 | Complete. Four operational limitations are listed in the Phase 7 section |
| Reviewer queue and customer sentences | Phase 8 | Complete. Recorded below |
| 10 Evaluation | Phase 9 | Complete. Recorded below. Evidence in `evals/reports/phase9.json` |
| 12 Frontend | Phase 10 | **Essential complete** 22 Nov 2026. Customer home, orders, cases list, new case, case detail; reviewer overview, queue, proposal detail. Product names are display-only. That day's Vitest was 54 passed. A later `npm test` on 28 November 2026 was **55 passed**. Deferred: AuthProvider RTL, Playwright, order-detail page, selected-product line under the new-case dropdown, P6 analytics |
| 11 Extensions, choose two | Phase 11 | Not started. Optional for a safe core. Langfuse, and a desktop client on the Orders MCP server only. Off the payment path |
| 12 Release work | Phase 12 | **Partial**. README, demo script, ADR 0003 note, CI workflow, and the GitHub remote are done. [Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877) passed on `eb1bc06`. The 25 November green run on `810c677` remains an earlier result. The demo video is linked from README.md. The 21 November **167 passed** figure is an earlier full-suite count. The 28 November full suite recorded **172 passed** |

## Final roadmap

Phases 0–9 are complete. Phase 10 essential UI is complete. Phase 11 is not started. Phase 12 is partial: the release docs, CI workflow, GitHub remote, and a green Actions run are in place. The demo video is linked from README.md. The numbered list below is the current plan. The 22 November wording that said git and Actions were still pending is kept in the Phase 12 section as history.

Prioritized next work, after the 25 November 2026 documentation pass:

1. **Show the accepted damage path.** Demo D in `docs/demo-script.md` uses two new Asha orders on `support_ui`. The desk-fan case is filed live and stays out of review for 24 hours. The desk-lamp case is already past that window. Approval asks the warehouse, and the demo sentence says the replacement has not shipped. Recording Demos A–C remains optional. [Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877) on `eb1bc06` remains the last recorded green run.
2. **Optional Phase 10 leftovers.** A confirmation under the new-case dropdown (product name and short order id). AuthProvider and route-guard RTL. Playwright. A dedicated order-detail page. None of these change refund logic.
3. **Optional Phase 11.** Langfuse tracing with no payment authority, and a desktop client attached only to the Orders MCP server. Neither may import `execute_approved_refund` or the decision route.

### Phase 8 — complete, reviewer queue and customer sentences

Completed on 21 November 2026. The purpose is to let a reviewer see a pending proposal without pasting an id, and to let `GET /tickets/{id}` return the sentence the workflow already decided. The React console was not part of Phase 8. It was built in Phase 10.

**Design.** `proposal_evidence` and `customer_context` are separate objects. Evidence is copied from the stored proposal payload: `order_id`, `amount_minor`, `policy_effect`, `policy_versions`, plus status, creation time, and `payload_hash`. The read does not recompute eligibility and does not search policy. `customer_context` is `{ ticket_id, summary }`. The summary is the customer's complaint, returned as plain text. It is not hashed, not passed to eligibility, and not sent into approval or payment. Any reviewer or admin can see every pending proposal. There is no assignment column. Citations stay off this response.

**Database.** Migration `0005` adds nullable `tickets.resolution_message`. Migrations `0001`–`0004` were not edited. Pytest applied `0005` to `support_test`. `support` was not upgraded.

**APIs.** `GET /proposals` lists `pending_approval` refund proposals. `GET /proposals/{id}` reads one. `POST /proposals/{id}/decision` still accepts only `approve` or `reject`. No execute route and no new MCP tool were added.

**Customer messages.** The graph writes the code sentence for an ineligible, order-status, rejected, or escalated finish. It does not write the ticket summary and it does not write a refund sentence into that column. `GET /tickets` returns the refund-row sentence when a refund exists, including a succeeded amount. Otherwise it returns `resolution_message`.

**Authorization and concurrency.** `require_reviewer` runs before a proposal lookup. A customer token receives 403. An unknown proposal id receives 404. Another customer's ticket remains 404 on the customer route. Two concurrent approves meet `uq_approval_per_proposal`: one request succeeds and the other returns 409. The approval row still stores the staff id from the token. Approve still recomputes eligibility and the payload hash. Approvals still expire after 24 hours, checked before a new provider POST.

**Files.** `migrations/versions/0005_ticket_resolution_message.py`, `app/db/models.py`, `app/api/proposals.py`, `app/api/customer.py`, `app/workflows/support_graph.py`, `docs/architecture.md`, `tests/integration/test_proposal_decisions.py`, `tests/integration/test_support_graph.py`, `tests/integration/test_customer_api.py`, `tests/integration/test_resolution_messages.py`.

**Tests.** The queue test keeps a hostile summary out of `proposal_evidence` and out of the approval audit, and it keeps the displayed amount at the stored paise after the order amount changes. It also expects `product_names` from the order item, not from the summary. Graph tests store the order-status, late-return, and escalation sentences, and they leave `resolution_message` empty after a succeeded refund. `test_resolution_messages.py` reads those sentences through `GET /tickets` and checks a cross-customer 404. The full suite recorded after Phase 8 was **167 passed** on 21 November 2026. A later full suite on 28 November 2026 recorded **172 passed**. Ruff passed on that date. The six Ruff findings named in the old audit were removed during the Phase 12 cleanup.

**What we learned.** A reviewer cannot use `GET /tickets`, because that route rejects staff with 403. The complaint has to travel on the reviewer response, but not inside the evidence object. Deriving every customer sentence from current status is not enough: an ineligible reason and an order status are not recoverable later unless the code sentence is stored. Payment text must stay on the ledger so an old stored sentence cannot claim a refund the provider did not confirm.

### Phase 9 — complete, original Step 10 evaluation

Completed on 21 November 2026. The purpose is a repeatable ledger harness, not a model-score script. It seeds private data, drives the real customer and reviewer HTTP paths, runs the workflow (in-process for most cases; live Celery for discovery), and compares Postgres and the mock provider with a frozen expected file.

**Result.** `uv run python -m evals.harness` scored **25/25**. Runtime **64.76 seconds** (`elapsed_ms` 64760). Database **`support_eval`**. `unauthorized_refunds=0`. `duplicate_payments=0`. Failures: none. Report: [`evals/reports/phase9.json`](evals/reports/phase9.json). Expected-ledger SHA-256: `968e054c87960dfa3df3a8eba3b4decd8cfa7e394360254ef2f86c7b67e2ee4b`. Application code, migrations, and `evals/expected.json` were not edited to force that pass.

**Design that ran.** Twenty-five distinct cases cover approved refunds, correct refusals, escalations, hostile ticket and policy text, unauthorized access, reviewer rejection, provider timeout and HTTP 500, lookup mismatch, and kill-before / kill-after recovery. There is no statistical holdout. Expected outcomes live only in `evals/expected.json`. The harness never calls `execute_approved_refund` itself. Redis for this run used database 15 so a default worker on database 0 does not consume harness messages. Cases that leave an open refund (7, 21, 22, 23) run after discovery cases 24 and 25. Case 25 waits for a `refund_reconcile_absent` audit before the later `workflows.run` POSTs once. The four Phase 7 recovery limits remain expected outcomes (case 24 may leave the run `awaiting_approval`; case 25 stays `reserved` through discovery; case 21 stays `unknown` after a finished graph).

**Files.** `evals/cases.py`, `evals/expected.json`, `evals/harness.py`, and the preserved report `evals/reports/phase9.json`. Pytest and `support_test` were not the scoring path. Database `support` was not written.

**What we learned.** A finished workflow cannot adopt a timed-out provider row; discovery is a separate actor. Beat must not see leftover open rows from earlier cases. A fixed sleep after a Beat log line is not proof of a 404 lookup. The source guard for `execute_approved_refund(` must not match its own string literal.

### Phase 10 — original Step 12 frontend

**Objective.** A React customer page and a React reviewer console on the APIs from Phase 8.

**P1 closed (22 November 2026).** Vite + React + TypeScript + Tailwind SPA in `frontend/`, proxy to FastAPI (no CORS). Auth: `sessionStorage` token, `POST /auth/token` then `GET /me` for actor/role (never JWT claims). Customer shell and reviewer shell. Live integration on database **`support_ui`**: customer and reviewer login, wrong-portal redirects, session restore, logout, invalid credentials, invalid token, responsive layout, reduced-motion, Vite `/health` proxy. Mock payments and Celery were not required for P1.

**Shipped screens (22 November 2026).** Customer: `/` home counts, `/orders`, `/cases`, `/cases/new`, `/cases/:ticketId`. Reviewer: `/review`, `/review/queue`, `/review/proposals/:id`. The cases list is live. It uses `GET /tickets`, highlights `escalated`, and does not show `created_at` because `TicketResponse` has no such field. Case detail polls `GET /tickets/{id}`: fast ~1.5s while reserved/submitted/processing, `awaiting_approval`, or open with a null message; slow ~10s while `unknown`; stop on succeeded/failed refund, resolved/escalated ticket, or a non-null message with no refund. Outcome fade is mount-only. Reviewer stats and rows come only from `GET /proposals`. Detail keeps evidence separate from the customer summary. The decision body is `approve` or `reject`. The UI classifies 409 by `detail` and treats 503 `decision recorded; workflow resume was not queued` as saved-with-retry.

**Product names.** Orders, the new-case options, the cases list, case detail, the reviewer overview, the queue, and proposal detail show `product_names` from the API. A missing list falls back to the short order id, or “—” on the case-detail Product field, so an old response cannot blank the page. The closed new-case dropdown includes the name; a separate confirmation under that dropdown was assessed and not built.

**Tests.** Vitest 3.2.4. Production modules covered: `casePolling` (12 fixtures), `proposalDecision` (8 fixtures), API client and errors, login/loadMe/logout and role helpers. RTL: `ProposalDetailPage` (503 Retry, 409 unlock, already-recorded lock) and `CasePage` (reserved null copy, stop polling, Refresh). The `npm test` on 22 November 2026 was **54 passed**. A later `npm test` on 28 November 2026 was **55 passed**, and the frontend production build passed. There is no AuthProvider or route-guard RTL, no cases-list test, and no Playwright run.

**Deferred.** AuthProvider and guard RTL. Playwright. A dedicated order-detail page. The new-case selected-product confirmation line. P6 analytics. Live approve and reject were used manually on `support_ui`; they are not a saved browser test.

**Customer page.** Create a ticket and read its status. The status text comes from the API. The page does not decide eligibility or amount.

**Reviewer console.** Show the pending queue, the stored evidence, the catalog product name, and approve or reject. The request body is the decision word only. Escalated cases are not in this queue. They are on the Escalations page, where a reviewer can reply or mark the case reviewed. That review does not approve a refund or a payment.

**Depends on.** Phase 8 (API) and Phase 9 (ledger harness green). Runtime demos use `support_ui` + Stage 5 worker when runs/refunds are exercised.

**Safety.** A direct API call that adds `amount_minor` or `reviewer_id` is still rejected. The UI has no provider URL and no path to `execute_approved_refund`.

**Acceptance.** Essential Phase 10 is met in code: a customer can list orders and cases, open a case, and read the verified sentence; a reviewer can list pending proposals and post approve or reject. P1 auth and shells were checked live on `support_ui`. A full browser recording of approve, reject, and the following customer sentence is still a Phase 12 demo, not a checked-in test. Desktop and a narrow layout are both implemented.

**Effort.** About four to six days total for Phase 10; P1 consumed the auth/shell slice.

### Phase 11 — original Step 11, choose two

The original list has three extensions. Two are selected. The third stays written down so it is not dropped, and it is not the plan.

**Selected: Langfuse tracing.** Observe workflow spans, tool reads, and approval waits. Tracing has no authority. It must not receive card data, raw tokens, or a way to call the provider. Effort about one to two days after Phase 9, so the traces are of the harness path.

**Selected: Claude Desktop or Claude Code connected only to the Orders MCP server.** That server is read-only: `get_order`, `get_return`, `get_refund_status`. The token is a customer MCP token. This matches ADR 0002. Do not attach the actions server and do not add an execute or approve tool for the session. Effort about one to two days. It needs a running orders server and a short-lived token from `scripts/issue_mcp_token`, which refuses every database except `support`. Use `support_test` only if that command is given a test-safe path. Do not point the desktop client at `support` until that database is deliberately upgraded.

**Not selected: three specialist agents compared with a single-agent baseline.** The core is one deterministic graph with no model. A second agent that classifies, chooses an amount, or calls payment would break the approval boundary. A comparison is allowed only as an isolated experiment whose tools cannot reach `execute_approved_refund`, the decision route, or the provider. It is not required for the product to be safe, and it is the option that fails the safety check if it is wired into the real workflow. Leave it unwired.

**Depends on.** A green Phase 9, so the extension is compared with a known ledger outcome.

**Acceptance.** Tracing shows a paused approval and a single payment span for Demo A. The desktop client can read an order for the token's customer and cannot create a refund. The specialist-agent code, if someone prototypes it later, is not imported by `app/workflows/support_graph.py` or `app/services/refunds.py`.

### Phase 12 — original Step 12 release

**Objective.** A stranger can set the project up, run the tests, and watch the three demos.

**Done in the tree.** `README.md` points at the architecture, the ADRs, and the Phase 9 report, and it states the deterministic graph. `docs/demo-script.md` covers Demos A–D. ADR 0003 says the shipped graph does not require an LLM. `.github/workflows/ci.yml` runs Ruff, pytest on `support_test` with Postgres and Redis services, and frontend `npm test` plus `npm run build`. The workflow’s pytest step rewrites away from a casual migrate of database `support` via the test guard. The Phase 12 Ruff edits removed the old `SIM117` findings in `tests/integration/test_schema_guards.py`, the unused pytest import in `tests/test_health.py`, and two nested-if findings in `evals/harness.py`.

**Pending as of 22 November 2026 (historical).** That pass said this folder was not a git repository, so there was no remote and Actions had never run. It also had not re-run Ruff or a full pytest since the 21 November **167 passed** result.

**State on 25 November 2026.**

1. The folder is a git repository. `main` tracks `origin/main` at `810c677` on `https://github.com/snehapankhi05/support-resolution-agent.git`.
2. [Actions run 3](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/45250933873) completed successfully on that commit. Backend Ruff and pytest succeeded. Frontend install, test, and build succeeded. This pass did not copy a test count from the log.
3. A full local `uv run pytest` count newer than **167 passed** is still not written down. Later tests exist, so 167 is stale. This pass did not run pytest or Ruff.
4. The three-minute video is not recorded.
5. Upgrading database `support` from its last stated Alembic `0002` through `0005`, and ingesting policy there, remains a separate approved write. It is not part of pytest and not part of closing Phase 12 unless that write is explicitly approved. Demo traffic for the UI has been using `support_ui`.

That item is out of date. `support` is Alembic `0006` and was not upgraded to `0010`. `support_ui` is `0010`. `support_eval` remains `0005`. `support_test` is `0010`.

**Depends on.** Phases 7, 8, 9, and 10. Phase 9's report is `evals/reports/phase9.json`. Phase 11 can land before or after the recording. The recording uses the deterministic path.

**Acceptance.** A clean machine follows the README and the three demos match the ledger: one succeeded refund, zero refunds for the blocked request, one provider record after the timeout recovery. CI is green on a pushed remote. Actions run 3 met that check on 25 November 2026, and [Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877) passed on `eb1bc06`. The README now links the demo recording. `STATUS.md` does not claim LangGraph is unstarted.

**Effort.** About two to three days, plus the recording.

## Audit of Phases 0–8

Read-only review on 21 November 2026 against `AGENTS.md`, `docs/business-rules.md`, `docs/architecture.md`, and the code. This pass did not rerun pytest, did not query a database, and did not change application code. The **167 passed** figure is the Phase 8 suite run from earlier the same day.

| Requirement | Result | Evidence |
|---|---|---|
| Integer paise, no refund floats | PASS | `amount_minor` is an integer in `refund_payload`, eligibility, and the provider body. |
| Code decides eligibility and amount | PASS | `evaluate_refund_eligibility` uses facts, not the ticket summary. `create_refund_proposal` stores that amount. |
| Human approval before payment | PASS | The graph pauses on `interrupt()`. `read_approval` requires the proposal and approval statuses to match. |
| Decision body is only approve or reject | PASS | `ProposalDecisionBody` forbids extra fields. `test_decision_body_cannot_name_a_reviewer_or_an_amount`. |
| Identity comes from the token's database row | PASS | `get_principal` reloads the customer or staff row. Approve stores `principal.id`. |
| Other customer's order or ticket is 404 | PASS | Customer routes filter on `customer_id`. `test_resolution_messages.py` checks a cross-customer ticket. Coverage is on `support_test`. |
| Staff on customer routes get 403; customers on reviewer routes get 403 | PASS | `require_customer` and `require_reviewer`. Queue test expects 403 for a customer token. |
| Payload hash and expiry bind the approval | PASS | Approve recomputes the hash. `approval_is_current` runs before a new POST. TTL is 24 hours. |
| Reserve, commit, then call the provider | PASS | `execute_approved_refund` reserves with `SELECT … FOR UPDATE`, commits, then looks up and maybe POSTs. |
| One idempotency key, no second payment on replay | PASS | Key is `refund-{proposal_id}`. Unique on `idempotency_key` and `proposal_id`. Graph replay and the killed-worker test expect one create. |
| `execute_approved_refund` is not an HTTP or MCP tool | PASS | The only call found is the graph pay node. MCP tools are `get_order`, `get_return`, `get_refund_status`, `search_policy`, and `create_refund_proposal`. |
| Reconcile looks up and does not POST | PASS | `reconcile_operation` has no `create_refund` call. Aged `unknown` plus a confirmed 404 becomes `failed`. |
| Crash after the provider accepts does not pay twice | PASS | `test_a_killed_worker_is_adopted_by_scheduled_discovery` and the in-process crash test. |
| Ticket retry does not close an intentional reopen | PASS | Retry requires `ticket_update_failed` newer than `ticket_update_retried`. `test_a_reopened_ticket_stays_open`. |
| Reviewer queue and stored evidence | PASS | `GET /proposals` and `GET /proposals/{id}` in `app/api/proposals.py`. Evidence is the stored payload. |
| Customer summary stays out of eligibility, hash, approval, and payment | PASS | Summary is read only to fill `customer_context`. The approval audit test expects no `summary` key. |
| Code sentences for ineligible, order-status, rejected, and escalated outcomes | PASS | `tickets.resolution_message` via migration `0005`. Graph tests and `test_resolution_messages.py`. |
| Succeeded refund text comes from the ledger | PASS | `GET /tickets` prefers the refund row. A stale `resolution_message` still yields the confirmed-amount sentence in `test_customer_api.py`. A paid graph leaves the column empty. |
| One graph, resume value ignored | PASS | `support_graph.py`. `test_forged_resume_does_not_pay`. |
| Policy permission is metadata, not chunk text | PASS | `current_refund_policy` and `refund_policy_decision`. Citation text is not in the hash. |
| Retrieval quality | PARTIAL | 26 live queries on `support_test`: Hit@1 23/26, MRR 0.923. One paraphrase missed `return-window`. No similarity cutoff. This audit did not repeat the search. |
| Worker recovery | PARTIAL | Beat, discovery, the live `workflows.run` order-status task, and crash-after-accept are tested. The four Phase 7 limits below are still true. |
| End-to-end ledger harness | PASS | Phase 9 scored 25/25 on `support_eval`. Report `evals/reports/phase9.json`. Unauthorized 0, duplicate 0. Frozen expected SHA-256 `968e054c87960dfa3df3a8eba3b4decd8cfa7e394360254ef2f86c7b67e2ee4b`. This documentation pass did not rerun the harness. |
| Frontend | PASS for essential Phase 10 | `frontend/src/App.tsx` has customer home, orders, cases, new case, case detail, and reviewer overview, queue, and proposal detail. The 21 Nov audit predated that app. Product names are display-only. |
| Release | PARTIAL | README, demo script, ADR 0003, and `.github/workflows/ci.yml` exist. On 25 Nov 2026 `main` is on GitHub at `810c677` and Actions run 3 is green. On 28 November 2026 `main` matches `origin/main` at `eb1bc06` and [Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877) passed on that commit. `d41e212` is the escalations commit from earlier that day. On 28 November the demo video was not recorded. It is now linked from README.md. The 21 November full-suite count remains **167 passed**. The 28 November full suite recorded **172 passed**. |
| Customer isolation on database `support` | NOT VERIFIED | Automated tests use `support_test`. This audit did not read `support`. The last stated version for `support` is Alembic `0002`. |
| This audit's own suite run | NOT VERIFIED | No pytest was started for this record. The number **167 passed** is carried forward from the Phase 8 run. |

The `0002` cell is the 21 November statement. A later read shows `support` at `0006`.

Phase 7 limitations, still present in code:

1. Beat publishes `payments.discover` only while a Beat process is running. The API does not start it.
2. Discovery updates the ledger and does not resume the graph, so a run can stay `awaiting_approval` after the refund is `succeeded`.
3. A `reserved` row with a confirmed 404 stays reserved. Discovery does not POST it.
4. There is no staff API that reopens a ticket.

Item 3 is the 21 November statement. On 30 November 2026, `payments.resume_reserved` calls `execute_approved_refund` for a `reserved` row. Reconciliation still does not POST.

Missing tests called out on 21 November, updated for what exists now: there is still no browser suite and no fresh hand check of database `support`. The Phase 9 harness case file does exist (`evals/cases.py`, `evals/expected.json`). There is still no test that Beat alone finishes a crash that happens before the provider accepts. That last result is the current design, not a missing assertion to force.

The six Ruff findings named in the 21 November audit (five `SIM117` in `tests/integration/test_schema_guards.py` and one unused `pytest` import in `tests/test_health.py`, plus two nested-if findings later found in `evals/harness.py`) were edited during the Phase 12 cleanup. The 21 November audit did not re-run `ruff check`. Ruff passed on 28 November 2026.

**Phases 0–10 essential scope are complete. Phase 9 is complete** (25/25, 0 unauthorized refunds, 0 duplicate payments). **Phase 10 essential UI is complete** on the existing APIs, including the cases list and display-only product names. Phase 12 is partial: GitHub and a green Actions run are done, and the demo video is linked from README.md. Phase 11 stays optional, unstarted, and off the payment path. The four Phase 7 limits remain product behavior. Escalated cases are visible to reviewers and admins. A reviewer can send a customer-visible reply or mark the case reviewed. That review does not assign, approve, reject, or pay. The workflow does not use an LLM to decide eligibility, amount, approval, or payment. Do not edit `evals/expected.json` to match a later bug; fix product code or setup only after approval.

## Known limitations that remain

- No similarity cutoff. Unrelated questions still receive a nearest citation. The headphones paraphrase can miss `return-window`.
- `support` has no published policy and cannot run the workflow until it is upgraded on purpose.
- The graph does not call MCP, so the ADR 0002 timing comparison is unmeasured.
- `execute_approved_refund` trusts the stored approval and has no caller identity. That stays safe while it is not exposed over HTTP or MCP.
- The advisory-lock loser is told the row is still `reserved` and does not wait. A later pass adopts a provider record that the winner stored.
- Any effective refund-metadata chunk can change permission, not only `policy_key=refund_policy`.
- If any return exists, the refundable total is the sum of the order's item amounts. Partial returns are out of scope.
- The mock provider's `/control` endpoint has no authentication.
- API and MCP tokens share one HMAC secret. They use different audiences and the MCP token is shorter-lived.
- Customer isolation on database `support` was not rechecked by hand. Automated coverage is on `support_test`.
- `docs/notes.md` still has blank answers. The Step 0 checklist in `STATUS.md` is still unchecked. This rewrite did not grade them.
- The old Ruff findings are no longer the current defect list. They were removed in the Phase 12 cleanup. A fresh `ruff check` was not run for the 22 November documentation pass. Ruff passed on 28 November 2026.
- Escalated tickets have a customer sentence. A reviewer can reply or mark the case reviewed. That review does not assign, approve, or pay.
- Product names are catalog display data. They do not change eligibility, approval, or payment.

## What this record did not verify

- A new `uv run pytest` for this 22 November documentation pass. The **167 passed** figure is that pass's last full-suite number. A later full suite on 28 November 2026 recorded **172 passed**.
- A new `npm test` or `npm run build` for this pass. The frontend run on 22 November 2026 was **54 passed**. A later `npm test` on 28 November 2026 was **55 passed**, and the frontend production build passed.
- A new `ruff check` for this pass.
- A new read of `support` or `support_test` during this edit.
- Whether the API, the workers, or the MCP servers are running.
- Git history, at the time of the 22 November rewrite. An earlier check reported that this folder was not a git repository. The 25 November 2026 entry in `docs/PROJECT_LEARNING_LOG.md` records the later remote and the green Actions run. That later entry did not rerun pytest.

## Audit on 29 November 2026

Read against the working tree on 29 November 2026. Application code, tests, migrations, configuration, and databases other than `support_test`'s normal pytest upgrade were not changed for this record. No refund was executed during the audit. The Dev recovery below happened earlier the same morning and is recorded as a demonstration, not as an automated test.

### What was run this day

| Check | Result |
|---|---|
| `uv run pytest -q` | **226 passed**, 2 warnings, 361.03 seconds. Finished 2026-11-28 21:45 UTC. `REDIS_URL` was `redis://localhost:6379/14` so the run would not use Redis DB 0 or the demo worker on Redis DB 1. Pytest's own guard pointed the suite at `support_test`. |
| `uv run ruff check .` | All checks passed. |
| `npm test` in `frontend/` | **64 passed** (Vitest 3.2.4). |
| `npm run build` in `frontend/` | Succeeded. |
| `npm run lint` in `frontend/` | Exit 0. Oxlint reported existing `set-state-in-effect` warnings and two `CasePage` warnings. They did not fail the command. |
| Phase 9 harness | Not run. |
| Browser reload of Dev's case after the recovery | Not done. The sentence below is the one `verified_customer_message` returns from the stored ledger. |

Alembic versions read after the suite, with no migration started by the audit: `support` `0006`, `support_ui` `0010`, `support_eval` `0005`, `support_test` `0010`.

Git: branch `main` matches `origin/main` at `f6bcfca`. [Actions run 6](https://github.com/snehapankhi05/support-resolution-agent/actions/runs/46145911877) on `eb1bc06` is still the last recorded green run. The working tree is not that commit. It contains the escalation reply and resolve changes, the damage-report path, replacement review, warehouse fulfillment, migrations `0006`–`0010` (those five files are untracked), the Demo D script, documentation, and a three-line edit to `evals/expected.json` case 8. `evals/harness.py` and `evals/reports/phase9.json` have no diff. Case 8 in the working tree expects a late damage report to resolve with the 7-day sentence. The frozen report still describes the older specialist sentence. The harness was not re-run, so that local expected file does not have a new score.

### What is implemented

The running product is one deterministic graph. The ticket category selects the branch. No model chooses eligibility, the amount, approval, or payment.

- **Refund request.** Python applies the 30-day return rule, a received and passed inspection, the refundable paise, and the effective refund-policy metadata. A passing case stores one pending proposal. Priya approves or rejects that proposal. `execute_approved_refund` reserves the paise, commits, looks up `refund-{proposal_id}`, and posts only when the provider has no record and the stored approval still matches. The customer sentence comes from the refund row.
- **Payment failure.** A timeout or a lost response on the send becomes `unknown`. Reconciliation looks the same key up and does not post. A matching provider record is copied onto the ledger. An aged `unknown` row with a confirmed 404 becomes `failed` and the reservation is released. A crash after the provider has accepted the payment can be adopted without a second post. That adoption is tested.
- **Order status.** The workflow reports the stored status. It does not escalate. A missing order fails the run. The written rule that a missing or stale shipping record should escalate is not what the code does.
- **Damaged item.** A report at or before delivery plus 7 days waits for a photograph for 24 hours. JPEG, PNG, and WebP are recognized by signature. After the window, a report with at least one photograph can be approved, rejected, or sent back for more information. Approval records a replacement request and does not refund. Warehouse fulfillment then uses its own idempotency key. The customer is told the item was sent only after a confirmed dispatch. A late report is closed with the 7-day sentence and is not escalated.
- **Escalation.** Only a refund request reaches the inbox, and only for a missing delivery timestamp, a failed inspection, a missing refund policy, or conflicting refund policy. The customer sentence is "A support specialist will review your case." A reviewer can reply or mark the case reviewed. That review does not approve a refund or a replacement.
- **Identity and money.** The actor comes from the token's database row. Another customer's resource is 404. Staff on customer routes are 403. Amounts are integer paise. `execute_approved_refund` is not an HTTP route and not an MCP tool. The graph is the only application caller.

### Dev's refund, demonstrated then recovered by hand

Dev's USB-C hub order `07e0575c-dda0-46c4-a5d8-e90ec708e380` was eligible: delivered, return received, inspection passed, 105000 paise committed at 0, no earlier refund. Dev filed a refund request. Priya approved proposal `525822a0-a96c-4fce-99b4-7f00f9a67871` at 2026-11-28 21:25:26 UTC. The payment mock on port 9001 was not running. The workflow reserved operation `ac7ecff2-9eb8-4ab3-ad63-4dfc4b4c788e` for 105000 paise under key `refund-525822a0-a96c-4fce-99b4-7f00f9a67871` and did not send a payment. The run then completed. Reconciliation recorded lookup failures and left the row `reserved`. The customer page kept polling. It could show "Payment processing — not confirmed yet." It could not show a confirmed refund, because none existed.

Later, with approval still valid, the mock was started in its default `succeed` mode. A lookup of the key was 404. `execute_approved_refund` was called once for that proposal. It reused the reserved row, did not add the 105000 paise again, and sent one payment. The result was `succeeded`, provider reference `mock_a92f9e5653c4461aa8357b6f0ca37cf2`, proposal `executed`, ticket `resolved`, committed amount still 105000, and one provider row for that key. The ledger sentence is "Your refund of ₹1,050 has been confirmed." The earlier lookup-failure audits remain. This was a manual call. It is not what the worker does when the provider comes back.

### Automatic recovery gap

This is a high-severity limitation of the core refund purpose. It is not a duplicate-payment bug. An approved refund can stay `reserved` indefinitely when the provider is down at lookup time.

`payments.reconcile` only looks up the stored key. A confirmed 404 on a `reserved` row is held: status and committed paise stay, and no payment is sent. `test_a_reserved_provider_record_is_adopted_without_a_post` expects zero creates for that case. `payments.discover` republishes open ids and does not post. The Celery task retries a failed lookup and then stops; further lookups depend on Beat or on another workflow finishing. The finished run does not enter the pay step again. Another approval returns "decision already recorded" and queues that finished run.

The safe retry already exists inside `execute_approved_refund`: same row, same key, lookup first, one post only for `reserved` plus a confirmed 404 while the approval still matches. Nothing in the worker calls it after the run has completed. A timeout or HTTP 500 on the send correctly becomes `unknown` and must not be posted again. Those two cases are different. The missing behavior is only the first one: the provider was unreachable before any send, then later confirms there is no record.

Recommended fix, not built: a worker task reached from `payments.discover` calls the existing `execute_approved_refund` for `reserved` rows only. Reconciliation stays lookup-only. Approval expiry still blocks the send and releases the reservation. Success is written only from a provider record. No new HTTP route.

### Other findings

| Gap | Kind | Severity | Why it matters |
|---|---|---|---|
| Approved refund stays reserved after a provider outage until someone calls `execute_approved_refund` | Limitation, core path | High | The Dev case needed that manual call. Automatic recovery is not implemented. |
| Celery Beat is a separate process. The API does not start it. After eight lookup retries the reconcile task stops | Operational risk | High | A quiet reserved or unknown row is not republished unless Beat, or another workflow, runs. |
| Redis DB 0 can hold a large old payment backlog. A worker pointed at DB 0 and the wrong database would drain it | Operational risk | High | Demo traffic uses Redis DB 1 and `support_ui`. The default Redis URL is DB 0. |
| The demonstrated damage path, escalation replies, and migrations `0006`–`0010` are uncommitted. A clone of `f6bcfca` does not contain them. CI has not run this tree | Release gap | High | The live demo and `origin/main` are not the same product. |
| A refund is still allowed after a replacement. Eligibility does not read replacement reports | Missing rule | Medium | One order can be replaced and refunded. That rule was left for a later stage. |
| `evals/expected.json` case 8 no longer matches the frozen 25/25 report | Evaluation drift | Medium | The harness must not be treated as a new score until it is intentionally re-run. |
| Shipping rule S2, escalate when the record is missing or stale, is not implemented. A missing order fails the run | Documentation differs from code | Medium | Order-status cases do not enter Priya's inbox. |
| A reserved refund whose approval expires stays reserved until something calls the pay function. That call then refuses the post and releases the paise | Limitation | Medium | Expiry does not by itself close the case. |
| There is no staff API to reopen a ticket | Limitation | Low | Already recorded as a Phase 7 limit. |
| Discovery can mark a refund succeeded in the ledger while the workflow run stays `awaiting_approval` | Limitation | Low | The customer sentence still comes from the ledger. |
| Reviewer fulfillment detail does not render `provider_reference`. The API returns it | Incomplete display | Low | The warehouse state sentence is shown. The reference is not. |
| A repeated damage-graph run can return an older sentence while `GET /tickets` shows the later fulfillment sentence | Limitation | Low | The customer page uses the stored ticket message. |
| No Playwright suite, and the new-case selected-product line was not built. This 29 November note also said no demo video; the recording is now linked from README.md | Future enhancement | Low | The component tests and the live walks cover the paths that were exercised. |
| Phase 11, Langfuse and an Orders-only MCP desktop client, is not started | Future enhancement | Low | Off the payment path. |
| The mock provider's `/control` endpoint has no authentication | Operational risk for a shared host | Low | It is a local demo process. Do not expose it. |
| Retrieval has no similarity cutoff. The 21 November search numbers were not repeated | Known retrieval limit | Low | Policy text does not authorize a refund. |

### What is genuinely in place

Integer paise, a human approval bound to `payload_hash`, reserve-then-call, one idempotency key, lookup before a new post, `unknown` instead of a blind retry, adoption of a provider record after a crash, customer text taken from the verified state, and no model-reachable execute tool. Those behaviors are covered by the suite that passed today. The damage, photograph, replacement-review, and warehouse paths are also in that suite. The Dev happy path plus the manual recovery were demonstrated on `support_ui`. The desk-fan and desk-lamp damage cases were demonstrated earlier. Automatic recovery of a reserved refund was not demonstrated, because it is not implemented.

### What should not be called production-ready

The provider must already be running before Priya approves, or the refund waits for a manual call. Beat must be running for unattended lookup retries. The releasable tree is the uncommitted working copy, not `origin/main`. Database `support` is still Alembic `0006` and checkpoints refuse that name. `support_eval` is still `0005`, and the frozen harness was not repeated after the damage-report change. A replacement does not block a later refund. There is no production payment provider, no authenticated control plane, and no recorded end-to-end demo.

### Recommended order

1. Add the worker retry that calls `execute_approved_refund` for a `reserved` row after a confirmed 404. Leave `unknown` lookup-only. Do not add an HTTP execute route.
2. When a commit is requested, split the working tree so `evals/expected.json` is not mixed into the feature commits, and do not treat the frozen Phase 9 report as a new score.
3. Decide whether a replacement blocks a later refund. That rule is not in this tree.
4. Record the demo only with the payment mock already in `succeed` mode. Dev's USB-C hub is now the succeeded refund. Asha's Headphones order was already refunded and should not be used again.
5. Phase 11 and the leftover UI tests stay optional.

## Stage 1 on 30 November 2026

The reserved-refund retry recommended above is now in the working tree. `payments.discover` publishes `payments.resume_reserved` with a proposal id. The task calls `execute_approved_refund`. Reconciliation does not POST. An `unknown` refund is not sent again. There is no new HTTP route. This is not committed. The 29 November statement that automatic recovery was not implemented describes that day's code.

The same-day suite on Redis DB 14, with the payment and warehouse URLs unset, was **232 passed, 1 failed**, 2 warnings, 413.77s. The failure was `test_a_killed_worker_is_adopted_by_scheduled_discovery`. Its worker shares one queue with warehouse retries, and each retry waited on `localhost:9002`, which was down. The payment tasks never started inside the 180-second wait. The test now points that worker at a local port that accepts and closes, so a down warehouse cannot use the wait. Rerun alone: **1 passed**, 135.62s. That is not a new full-suite count.

A later suite the same day was **232 passed, 1 failed**, 2 warnings, 484.74s. `test_beat_discovers_an_open_refund_without_a_manual_publish` stayed `unknown` because warehouse tasks on the shared queue used the 180-second wait. Warehouse discovery and `fulfillment.advance` now use the `fulfillment` queue. Payment reconciliation and `payments.resume_reserved` stay on `celery`. The Beat test also points its worker at a local port that accepts and closes. Its payment assertions are unchanged. The following suite on Redis DB 14, with the payment and warehouse URLs unset, was **235 passed**, 2 warnings, 573.20s.

## Current record on 30 November 2026

This section describes the working tree as inspected on 30 November 2026. `HEAD` is `f6bcfca44073c6a26db06c3034cb08015bc4097a`. `git status -sb` showed `main...origin/main` with no ahead or behind count. The damage path, reserved-refund recovery, fulfillment queue, and migrations `0006`–`0010` are in the working tree and are not in that commit. No application code was changed for this record. The Phase 9 harness was not run.

### Purpose

One fictional electronics store. A customer opens one ticket. Code investigates from the stored category. A reviewer approves any refund. Ordinary Python then pays at most once. The customer sees only a verified sentence. The project is a portfolio system for that boundary. It is not a production payment service, and it does not call a language model.

ADR 0003 records an earlier idea that an LLM would classify the request and draft the reply. That idea is not the workflow. `app/workflows/support_graph.py` does not import or call a model. The first lines of `README.md` still say “the AI suggests.” The ADR and the README note under the architecture table are the accurate description.

### Scope that the code implements

In scope: order-status explanations, full refunds of a returned item in integer paise, damage reports with photographs and a human replacement decision, warehouse acceptance or dispatch, and specialist review of specific refund escalations.

Out of scope in the code: partial refunds, chargebacks, email or SMS, a real payment provider, and an analytics dashboard. Business rule S2, escalate a missing or stale shipping record, is written in `docs/business-rules.md` and is not implemented. Order status is a column on `orders`. There is no shipping service. A `damaged_item` ticket does not enter the Escalations inbox.

### Stack

Python 3.11 or newer (`pyproject.toml`). FastAPI, LangGraph, Celery, SQLAlchemy, Postgres with pgvector, and Redis. The React app in `frontend/` uses Vite, React 19, React Router 7, and Tailwind 4. Tests use pytest, Vitest 3.2.4, and Testing Library. Lint scripts are Ruff for Python and oxlint for the frontend. Money is integer paise. The local payment mock listens on port 9001. The local warehouse mock listens on port 9002.

### How a case moves

The customer submits a category and an order. `POST /runs` stores one `running` row and enqueues `workflows.run` with the run id. The graph loads the ticket, reads the order, return, and refund state in-process, and branches:

- `order_status` stores an explanation and does not propose a refund.
- `refund_request` calls `create_refund_proposal`. Eligibility is `evaluate_refund_eligibility`: delivered, owned by the caller, return requested within 30 days, return received, inspection passed, and a positive refundable balance. Policy permission comes from `current_refund_policy` metadata, `applies_to=refund` and `effect=allow`. Chunk text is not an input. A passing case stores one `pending_approval` proposal whose hash covers the order, the amount, `policy_effect`, and `policy_versions`. Failed inspection, missing delivery, missing policy, or conflicting policy sets the ticket and the run to `escalated` and stores “A support specialist will review your case.” Ordinary ineligible cases finish as explanations and create no staff task.
- `damaged_item` calls `apply_damage_report`. A report at or before delivery plus 7 days is `awaiting_photos`. A later report is ineligible and resolved. This branch does not escalate and does not refund.

`interrupt()` pauses a refund proposal. The value passed to `Command(resume=...)` is ignored. The reviewer decides `approve` or `reject` at `POST /proposals/{id}/decision`. The staff id comes from the token’s database row. After the approval commits, the same run is queued. `execute_approved_refund` locks the order with `SELECT … FOR UPDATE`, reserves the paise, commits, looks up `refund-{proposal_id}`, and posts only when the provider has no record and the stored approval, amount, and payload hash still match. A timeout or HTTP 500 on the send stores `unknown` and does not post again. A second call adopts a matching provider record.

Reviewers list only `pending_approval` proposals. Escalated tickets are a separate list, `GET /escalations`. A reply stays on the escalated ticket. Marking it reviewed sets `resolved` and the headline “This review did not approve a refund or a replacement.” That action does not pay and does not create a replacement.

Photographs are accepted while the report is `awaiting_photos`, the upload is within 24 hours of `reported_at`, and fewer than five images are stored. The bytes must be JPEG, PNG, or WebP. After the 24-hour window, one or more photographs can be reviewed. Approval inserts `replacement_requests.status = requested` and does not refund. `fulfillment.advance` then looks up `replacement-{request_id}` and posts only when the warehouse has no record. The customer is told the item was sent only after a confirmed dispatch. `unknown` is not posted again.

A replacement does not block a later refund. `evaluate_refund_eligibility` does not read `replacement_reports`.

### Orchestration, retrieval, MCP, and recovery

LangGraph checkpoints live in schema `langgraph`. `app/workflows/checkpoints.py` refuses database name `support`. Checkpoints are not the ledger. The ledger is `orders.refund_committed_minor` and `refund_operations`.

`search_policy` returns citations. The graph does not call it and does not store citations on the proposal. Live search is lexical unless `POLICY_EMBEDDINGS=1`, which loads `BAAI/bge-small-en-v1.5` at 384 dimensions through `fastembed`. Tests use `StubEmbedder`. Fusion is reciprocal rank fusion, `1 / (60 + rank)`, with no similarity cutoff. The 21 November retrieval numbers in the Step 6 section remain that day’s record. They were not repeated on 30 November.

The MCP servers on ports 8101–8103 expose order reads, policy search, and `create_refund_proposal`. Tool schemas have no `customer_id`. Another customer’s row is a not-found. They cannot approve or pay. The graph calls the same Python functions in-process. It does not open an MCP session.

Identity for HTTP routes comes from the login token’s database row. The role claim in the token is ignored. Customers receive 403 on staff routes. Staff receive 403 on customer ticket routes. Another person’s resource is 404.

`payments.reconcile` only looks up the stored key. An aged `unknown` row with a confirmed 404 becomes `failed` and releases the paise. `reserved`, `submitted`, and `processing` stay reserved on a lookup 404. `payments.resume_reserved` is separate. It receives a proposal id, not an amount, and calls `execute_approved_refund`. The publisher selects `status = reserved` only. An expired approval or a changed amount or hash releases the reservation and does not post. Two overlapping resumes share the advisory lock, so one send is stored.

`workflows.run`, `payments.discover`, `payments.reconcile`, and `payments.resume_reserved` use `reconciliation_queue()`. The default name is `celery`. `RECONCILE_QUEUE` replaces it. `fulfillment.discover` and `fulfillment.advance` use `fulfillment_queue()`. The default name is `fulfillment`. `FULFILLMENT_QUEUE` replaces it. Nothing refuses the two names being equal. `enqueue_workflow` uses `delay()`, so `workflows.run` stays on Celery’s default `celery` queue even when `RECONCILE_QUEUE` is set. Beat is a separate process. The API does not start it. A solo worker that listens to both queues still runs one task at a time. Messages already stored on `celery` are not moved.

### Databases and migrations

Committed migrations on `f6bcfca` stop at `0005`. The working tree adds `0006` escalation messages, `0007` replacement reports, `0008` photographs, `0009` review decisions, and `0010` fulfillment. A read-only count on 30 November 2026, using the application URL with only the database name changed, found:

| Database | Alembic | What the rows are |
|---|---|---|
| `support` | `0006` | Not the seed shape. 19 customers, 10 staff users, 11 login accounts, 39 orders, 39 order items, 13 tickets, 30 returns, 9 refund operations. Replacement tables are absent. Policy documents and chunks are 0. Checkpoints refuse this database name. |
| `support_ui` | `0010` | The live demo database. Counts are below. |
| `support_eval` | `0005` | Harness residue, not the seed. 50 customers, 1 staff user, 51 login accounts, 25 orders, 25 tickets, 19 returns, 10 refund operations. One policy document, `eval-case-23`, with one chunk. Replacement tables are absent. |
| `support_test` | `0010` | Pytest residue, not a demo dataset. 3706 customers and 2934 orders were present. Do not describe those rows as seed data. |

`scripts/seed.py` refuses to run as a description of every database. It deletes and recreates rows whose subject starts with `seed|`. The script checks `len(CUSTOMERS) == 10` and `len(ORDER_KINDS) == 30`. The kind list is 8 eligible, 6 too old, 3 outside the 30-day window, 4 failed inspection, 3 return not received, 3 not delivered, and 3 already refunded. Returns are created for every kind except `too_old` and `not_delivered`, which is 21 returns. Tickets, runs, proposals, approvals, and succeeded refunds are created only for the 3 refunded orders. The script creates 1 reviewer, Priya, and 11 login accounts. It creates no replacement report, photograph, request, fulfillment, escalation message, or policy row. `scripts.provision_logins` is the login path the seed module tells the operator to use. The seed password constant is `demo-password`.

`policies/refund_policy_v1.md` has 8 `##` sections. `app/services/policy_ingest.py` creates one chunk per section. The manifest is version 1, `refund_policy`, effective 2026-01-01, `applies_to=refund`, `effect=allow`, `return_window_days=30`.

On `support_ui` the same read found the seed shape plus later demo use:

| Record | Count | Source |
|---|---|---|
| Customers | 10 | Matches the seed list. |
| Staff users | 1 reviewer | Matches the seed reviewer. |
| Login accounts | 11 | Matches 10 customers plus Priya. |
| Catalog order items | 30 | `product_id` values that are not `sku-demo-%`. |
| Demo order items | 5 | `sku-demo-damage-open` Demo desk fan, `sku-demo-damage-review` Demo desk lamp, and the three photo orders frame, album, and light. `scripts/demo_damage_case.py` inserts these and refuses every database except `support_ui`. |
| Orders and order items | 35 each | 30 catalog plus 5 demo. |
| Returns | 21 | Matches the seed rule. No extra returns were present. |
| Tickets whose summary starts with `Seed refund` | 3 | The seed’s completed refunds. |
| Tickets in total | 28 | 3 seed tickets plus 25 later tickets. Categories on that read: damaged item 1 awaiting customer, 4 escalated, 3 resolved; order status 7 open; refund request 1 escalated, 5 open, 7 resolved. |
| Refund operations | 7, all `succeeded` | 3 with `provider_reference` like `seed|pay-%`, and 4 others. |
| Replacement reports | 4 | 2 approved, 1 ineligible, 1 `ready_for_review`. |
| Photographs | 3 | Not created by `scripts/seed.py`. |
| Replacement requests | 2 | Both `requested`. |
| Fulfillments | 2 | 1 `pending`, 1 `accepted`. |
| Replacement decisions | 2 | |
| Escalation messages | 1 | |
| Policy documents | 1 | `refund_policy` version 1, effective 2026-01-01, source `policies/refund_policy_v1.md`. |
| Policy chunks | 8 | `approval`, `delivered-orders`, `existing-refund`, `failed-inspection`, `missing-or-conflicting-policy`, `received-and-inspected`, `refund-amount`, `return-window`. Each stored metadata effect is `allow` and `applies_to` is `refund`. |

`support` and `support_eval` were not reseeded. Their counts above are whatever those databases currently hold.

### Tests

Backend categories in `tests/` cover auth, eligibility, refund execution, reconciliation, recovery, the graph, MCP, policy retrieval, escalations, damage reports, photographs, replacement review, warehouse fulfillment, and Celery workers. Frontend tests are Vitest component and module tests. There is no Playwright suite in the repository.

Saved full-suite output, newest first:

| When | Command evidence | Result |
|---|---|---|
| 30 November 2026, log started 14:32 UTC | `uv run pytest -q` with `REDIS_URL=redis://localhost:6379/14` and the payment and warehouse URLs unset. The log is the terminal session titled “Run full backend suite on Redis 14.” Pytest rewrites the database to `support_test`. | **235 passed**, 2 warnings, 573.20s. Exit code 0. This is the latest full backend suite. It includes the queue-split tests and the Beat discovery test. |
| 28 November 2026, log started 21:39 UTC | `uv run pytest -q` with the same Redis database 14 and the provider URLs unset. | **226 passed**, 2 warnings, 361.03s. Older than the 235 result. |
| 28 November 2026, log started 11:49 UTC | `npm test` in `frontend/`, which runs `vitest run`. | **55 passed**, 9 files. This is the latest saved frontend full-suite log found. No later `npm test`, `npm run build`, or `npm run lint` log was found for 30 November. |
| 21 November 2026, recorded in the Phase 8 section of this file | `uv run pytest -q` | **167 passed**, 218.82s. Historical. |
| Phase 7 section of this file | `uv run pytest -q` | **164 passed**, 193.16s. Historical. |
| End of Step 6 in this file | full suite | **119 passed**. Historical. |

A full `uv run ruff check .` was not saved on 30 November. Ruff was run that day only on `app/worker.py`, `tests/unit/test_reconcile_queue.py`, and `tests/integration/test_celery_recovery.py`, and that command printed `All checks passed!` GitHub Actions was not re-queried. The repository text still points at Actions run 6 on `eb1bc06` as the last recorded green CI run. That run does not contain the uncommitted working tree.

### Evaluation

`evals/cases.py` defines 25 cases, numbers 1 through 25. `evals/harness.py` runs them on database `support_eval`, hashes `evals/expected.json`, and writes `evals/reports/phase9.json`. It counts unauthorized refunds and duplicate payments, and it exits if either count is not zero. After migrating, it exits unless `alembic_version` is exactly `0005`. The current working tree’s migration head is `0010`, so running this harness would upgrade `support_eval` and then exit on that check. It was not run for this record.

The frozen report file says `"database": "support_eval"`, `"passed": true`, `"failures": []`, and metrics `unauthorized_refunds` 0 and `duplicate_payments` 0. Its `expected_sha256` is `968e054c87960dfa3df3a8eba3b4decd8cfa7e394360254ef2f86c7b67e2ee4b`. The SHA-256 of `HEAD:evals/expected.json` is that same value. The SHA-256 of the working-tree `evals/expected.json` is `bc2e7b222ab242eef6cd41158d51bc9baae5540c7e0a7f32f8f7cee4557836ad`. `git diff HEAD -- evals/expected.json` changes only case 8: `escalated` / “A support specialist will review your case.” becomes `completed` / `resolved` / “A damage report must be made within 7 days of delivery. This report was recorded after that window.” The report’s case 8 is still the escalated specialist result. `evals/harness.py` and `evals/reports/phase9.json` have no diff against `HEAD`. Both files were last committed in `a892215` on 23 November 2026, message “Integrated project.” `STATUS.md` records the harness runtime as 64.76 seconds. That duration is not a field in `phase9.json`.

Those 25/25, zero unauthorized refunds, and zero duplicate payments are the frozen report for the committed expected file at Alembic `0005`. They are not a score of the current working tree, and they are not a score of the edited case 8 expectation. The 30 November pytest suite is the test evidence after the later implementation. It is not a substitute for the harness.

Resume-safe claim: the frozen Phase 9 report scored 25 of 25 ledger cases on `support_eval`, with no unauthorized refund and no duplicate payment, against the committed expected file. Do not claim that the current code or the current expected file was re-scored.

### What is working, and what is not

Working in the working tree, with the 30 November suite as the test evidence: login and ownership checks, deterministic refund eligibility, human approval bound to `payload_hash`, reserve-then-call, lookup before a second post, `unknown` without a blind retry, reserved resume through `payments.resume_reserved`, damage reports, photographs, replacement review, warehouse fulfillment, escalation replies, and the React routes for those jobs.

Not in the published commit `f6bcfca`: the uncommitted and untracked paths listed by `git status --short` on 30 November, including migrations `0006`–`0010` and the damage and warehouse modules. A clone of `origin/main` does not contain that behavior. CI has not run this tree.

Not implemented: a language model on the decision path, shipping rule S2, a refund blocked by an existing replacement, a startup refusal when the two queue names match, Playwright, and Phase 11. The demo video is linked from README.md. `support` is still Alembic `0006`. `support_eval` is still Alembic `0005`.

The 21 November retrieval Hit@1 23/26 figure and the older pytest counts in the phase sections stay historical. They were not remeasured for this record.
