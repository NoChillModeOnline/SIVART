# SIVART threat model

Status: draft, 2026-11-12, written against branch `worktree-ollama-model-roles` (PR #27, based on `db79cd1`). Not a security
audit and not a claim that SIVART is production-ready: it is a single-owner, localhost, development-stage system.
File:line references were read in this worktree on that date; line numbers drift, so re-check before relying on one.

Status words used here: **implemented**, **verified** (a test or live run exists), **proposed** (designed, not in
the repo), **deferred**, **blocked**. The Phase 1 work-order slice (`workflow-states.md`, ADR 0005) is now
**implemented** in PR #27: unit and Postgres integration tests pass, but it has not been run
against a live desktop and it uses a FAKE adapter only (T14-T19). Other items marked `proposed` are still
absent.

## Assets

| Asset | Where | Why it matters |
|---|---|---|
| `OWNER_API_TOKEN` | `.env`, owner's head, desktop Rust process | Grants every owner route, including approve and execute |
| `ENCRYPTION_MASTER_KEY` | `.env` | Decrypts `approvals.sealed_arguments` of live requests |
| Database owner credentials (`MIGRATION_DATABASE_URL`) | `.env` | Can bypass the audit triggers (README, Current limitations) |
| `audit_log`, `run_events`, `runs`, `approvals` | Postgres | The record of what was proposed, approved and run |
| Approved repo roots and vault folders | `REPO_ROOTS`, `SIVART_APPROVED_ROOTS` | Read by skills; written only through approved tools |
| Third-party credentials (`ANTHROPIC_API_KEY`, `DISCORD_BOT_TOKEN`) | `.env` | Spend money or act as the owner elsewhere |
| Owner's attention | Approval card | An approval is only as good as what the card shows |

## Trust boundaries

1. Network client to API (`apps/api`): bearer token or signed cookie. Loopback only by convention (uvicorn default
   host, Postgres published on `127.0.0.1`, `compose.yaml:15`); nothing enforces it for the API process itself.
2. Model output to application code: always untrusted text that may become a `Proposal`.
3. Proposal to `ActionGate`: the only place a call becomes an `AuthorizedAction`
   (`packages/policy/gate.py:92`, `:155`).
4. `ActionGate` to `Executor`: HMAC seal with a per-process key (`packages/policy/seal.py:22`, `:42`).
5. Executor to tool handler: the handler is trusted to be idempotent but not to report truthfully (see T6).
6. Application role to Postgres: `sivart_app` cannot DELETE, TRUNCATE or alter `audit_log` (migrations 0001, 0002,
   0006; `tests/integration/test_db_privileges.py`).
7. Desktop Rust client to API: cookie jar in memory, bearer sent only at login (`apps/desktop/src-tauri/src/api.rs:84`,
   `:169`).

## Untrusted inputs

Emails, calendar bodies, issues, pull-request text, documents, web pages, repository content, tool output and model
output are all attacker-controllable. Today only repository facts (read-only `project-status` skill), the owner's own
text (`/propose`) and Obsidian notes reach a model. No email, calendar, issue or web connector exists, so the
dangerous inputs are `disconnected`, not defended: when a connector is added, each is an injection channel.

## Attacker goals

- Make SIVART perform an external effect the owner did not intend (send, write, delete).
- Get an approval to cover something other than what the owner saw.
- Make an effect happen twice, or claim an effect that did not happen.
- Steal the owner token, encryption key or third-party credentials.
- Persist (poisoned memory, widened allowlist) so later runs act on the attacker's behalf.
- Escape the approved folders or run code on the host.

## Threats, mitigations, residual gaps

| # | Threat | Existing mitigation (verified by reading) | Residual gap |
|---|---|---|---|
| T1 | **Prompt injection into proposals.** Hostile text makes the model propose a harmful call. | Model output is a proposal only; `build_propose_router` gets no gate or executor (`apps/api/propose.py`, CLAUDE.md). Policy is code: unknown tool, bad args, missing key deny; reads allow; internal writes deny unless allowlisted; `external_effect` always needs approval and cannot be allowlisted (`packages/policy/engine.py:30`, `:42`, `:59-67`). Idempotency keys come from `derive_key`, never the model. 25 hostile replies run in CI (`tests/evals/test_proposer_adversarial.py`); live eval passed after a rerun on 2026-11-10. Runs give the model no tools. | Injection can still shape *what the owner is asked to approve* (wording, target, payload). The card shows redacted arguments and `hidden_fields` (`packages/policy/approvals.py:79-86`), so a redacted field cannot be reviewed in full. No content labelling of untrusted provenance on the card exists. Live eval is a sample, not a proof. |
| T2 | **Approval payload mutation.** Change arguments after approval. | Fingerprint is SHA-256 over canonical tool + arguments (`packages/tools/calls.py:41`); `consume` refuses on fingerprint or key mismatch (`packages/policy/approvals.py:138`, `:141`). `authorize_stored` re-validates the decrypted arguments through the same path (`gate.py:195-225`). The seal covers fingerprint, key, via, request id, nonce and time (`seal.py:32-39`). DB trigger forbids reviving states (`migrations/versions/0008_approval_state_machine.py:43-72`). | Fingerprint binds only tool and arguments. Provider, account and target scope are not bound (plan, conflict 2): `proposed`, and a safety-boundary change that needs owner review. Idempotency key is outside the fingerprint, checked separately (`approvals.py:140`). |
| T3 | **Approval replay.** Reuse an approval or action. | `consume` flips `approved` to `consumed` by compare-and-set before minting (`gate.py:170`); a second caller loses. Executor rejects replayed nonces (`executor.py:77`) and actions older than 5 minutes (`executor.py:72`). Ciphertext is dropped at every terminal state (`approvals.py:60`, migration 0004). | Replay set is process-local (T7). A consumed approval whose process died before the handler ran stays `consumed` with no effect and no `failed` mark (see T4). |
| T3b | **Approval expiry.** Stale approval executes later. | Default TTL 15 min (`gate.py:32`); `consume` and `_decide` check `expires_at` (`approvals.py:113`, `:136`); API sweeps stale rows every 300 s (`apps/api/main.py:62`, `:107`); list and get also expire lazily (`apps/api/approvals.py:62`, `:70`). | Sweep runs inside the API process only; if the API is down, rows stay `pending` in the DB but cannot be consumed (the time check is in code, not in a DB constraint). |
| T4 | **Double write after crash.** Process dies mid-effect; a retry writes again. | Handlers must be idempotent on the key; `notes.create` uses a unique index and `ON CONFLICT DO NOTHING` (`packages/tools/notes.py:26`, `:61`). Once the handler is called, the approval stays `consumed` and is not reopened (`executor.py:86-87`, `gate.py:188`). A failed request frees its key for a fresh ask because the handler is idempotent (`gate.py:249-255`, migration 0008 index). Runs: orphan recovery marks started runs `failed` (`packages/runs/service.py:287`). | Work orders add read-back reconciliation (T15, `implemented`, simulated-crash tests pass). Direct `/actions` calls and runs still have no reconciliation: a `consumed` approval with no effect is checked by hand (`recovery-runbook.md`). No tool has been tested against a real SIGKILL. |
| T5 | **Executor lies about success.** Handler returns "ok" when nothing happened. | Executor records only that the handler returned without raising (`executor.py:97`, `:105`); runs likewise succeed when the handler returns (`service.py:197-200`). | Partly closed. Work orders are `completed` only after `CreateTaskVerifier` reads the effect back through `TaskReader.read_back` (`CreateTaskVerifier.verify`); see T14b. Direct `/actions` calls and skill runs remain self-reported, and the one verifier covers only the fake adapter. |
| T6 | **Handler errors leak data.** | Only the exception type is logged and returned (`executor.py:99-103`); run failures store reason code and type (`service.py:60-73`). | Handlers return `output` dicts to the API caller; a new handler could put secrets in it. Needs review per tool. |
| T7 | **Process-local state.** Rate limits, executor replay set, action sealer key. | Documented as one-owner, one-process (`apps/api/ratelimit.py:16-21`, README). Sealer key is per process by design, so a restart invalidates unspent actions (`seal.py:22`). | Restart resets lockout counters and the failed-login window; counters evict the oldest key past 1,024 clients (`ratelimit.py:67-72`). Two API processes would each have their own budget and replay set. Never run more than one API. Keep the API on loopback and start uvicorn with `--no-proxy-headers` (README) or a caller can choose its own client address. |
| T8 | **Cookie vs bearer auth paths.** | One guard for all owner routers (`OwnerAccess` and `OwnerGuard` in `apps/api/auth.py`). Bearer: `hmac.compare_digest` in `OwnerAccess.admit`, shared failure lockout checked first. Cookie: HMAC signed, generation-checked (`SessionSigner.valid`), needs allowed Host, allowed Origin, and a CSRF header on writes (`OwnerAccess._check_cookie`). Key derives from the token, so rotation ends sessions (`SessionSigner.__init__`). | This PR makes `/approvals`, `/actions` and `/workorders` session-capable (cookie) through the shared `SessionSigner` (`apps/api/approvals.py`, `actions.py`, `workorders.py`, `main.py:162-203`): implemented, unit tests pass (`tests/unit/test_approvals_session.py`: cookie read, write with CSRF, missing CSRF, forged cookie, foreign Host, signed-out cookie; budget and lockout moved to `test_session_auth.py`, and every route is swept by `test_owner_route_sweep.py`; `test_workorders_api.py:183-243`), `e2e/workflows.spec.ts` approves through the Approvals page but was not run locally (no Docker/Postgres; CI runs it), and nothing was run against a live desktop. Before this PR the approvals router was bearer-only, so the desktop's cookie requests would have got 401 (from code reading, not a live request). See T19. Cookie is not `Secure` over plain HTTP (ADR 0003). Cookie and bearer grant identical power. Same-origin XSS in the web GUI could act as the owner; the GUI renders report text as text, with a CSP (ADR 0003). |
| T9 | **Secrets in logs.** | `redact` and a processor scrub keys, URL credentials and token shapes (`packages/observability/logging.py:12`, `:36`, `:52`); gate audit fields pass through `_clean` (`gate.py:53`); `sealed_arguments` is excluded from serialization (`approvals.py:55`). Tests in `tests/security/test_log_redaction.py`. | Pattern-based: an arbitrary secret with no key name and no known shape is not caught. Rule: never log arguments or messages (CLAUDE.md). `.env` is plaintext on disk (not mode 600 on Windows). |
| T10 | **Worktree is not a sandbox.** Engineering tasks run code. | Today nothing executes model-chosen code: the only subprocess is fixed-argv `git` with a scrubbed environment and no shell (`packages/skills/collector.py:90`, `:111`); skills read via `resolve_within`; no shell or browser tool exists. | **No isolation boundary exists.** A git worktree shares the user's filesystem, credentials and network. **Unattended engineering execution must stay disabled** (`blocked`) until a real boundary exists (for example a container with no network and no credentials mounted; `proposed`, Phase 4). |
| T11 | **Standing consent.** "Always allow X" rules widen autonomy. | Not implemented: external effects can never be allowlisted (`engine.py:42-46`). | `deferred` to Phase 5 or later by decision; must never cover high-risk classes. Until then every external effect needs a fresh approval. |
| T12 | **Database privilege.** | App role has no DELETE, TRUNCATE or DDL; audit and run events are append-only by trigger (migrations 0001, 0006; CLAUDE.md). | The owner role bypasses triggers; its credentials must stay out of the running app. `runs` transitions are guarded only by conditional UPDATEs, not by a DB trigger (`packages/runs/sql.py:199-230`). |
| T13 | **Audit gaps.** | Gate fails closed if the audit write fails (`gate.py:146-152`, `:182-185`, `:283-287`). | Audit rows cover gate and executor events; run state changes live in `run_events`, a separate stream. No cross-linking guarantee between a run and the approval it caused (`awaiting_approval` is unused; `docs/sivart-os.md`). |

### Work-order threats (T14 and later; `implemented` in PR #27, fake adapter only)

| # | Threat | Mitigation (read in code; test named) | Residual gap |
|---|---|---|---|
| T14 | **Crash mid-effect.** The process dies after the handler wrote but before the receipt or the state move. | The receipt row is written before the move to `verifying` (`service.execute`). `reconcile` accepts `running`, `ready` and `verifying` only after `DEFAULT_RUNNING_LEASE` (10 minutes; else 409 `too_recent`), then reads the effect back and **never calls the tool again** (`service.reconcile`). `ready` with an approval still unspent goes back to `awaiting_approval` (`returned_before_run`). A handler error becomes `needs_reconciliation`, not a retry. Receipts and verifications attach only in `running`, `verifying`, `needs_reconciliation`, `cancelled` (`EVIDENCE_STATES`). The adapter write is idempotent on a unique key (`fake_tasks.py`, `SqlFakeTaskAdapter.create`). Tests: `test_crash_between_write_and_receipt_*` (unit and Postgres), `test_one_idempotency_key_creates_exactly_one_task`. | Crashes are simulated, not a real SIGKILL. **Nothing sweeps** stuck work orders; reconcile is a manual call. The executor has **no handler timeout**, so the 10 minute lease is not tied to one: a handler running longer can lose the race (reconcile may read back nothing and fail the order; a late receipt is then refused). |
| T14b | **Lying or wrong adapter.** The adapter says it created a task that does not exist, or a different one. | The verifier sees only a `TaskReader`, cannot call `create`, and ignores the executor's output; missing task gives `failed` / `task_missing`, title difference gives `failed` / `title_mismatch`, an unreadable store gives `inconclusive` (`CreateTaskVerifier.verify`). The database refuses `completed` without a `passed` `verification_results` row (migration 0011 trigger). Tests: `test_lying_adapter_is_caught_by_the_verifier` and the wrong-title and unreadable cases in `test_orchestrator.py`. | The fake adapter and its verifier share one table and one process, so the "separate path" is separate code, not a separate system. A real adapter needs a truly independent read. A verifier compares title only. |
| T15 | **Reconcile resend.** Reconcile or a repeated `execute` performs the effect twice. | Reconcile only reads. `execute` moves `awaiting_approval -> ready` by compare-and-set; a second caller gets `conflict` or `not_awaiting_approval`, and the approval is `consumed` once (`test_replay_of_execute_is_refused_and_spends_once`, `test_two_concurrent_executes_only_one_wins`). An approval linked to a work order cannot be spent through the generic `POST /approvals/{id}/execute`: 409 `work_order_approval`, so the receipt and verification cannot be skipped. `cancel` denies the approval before moving the order. Receipts are unique per step (`uq_receipts_step`). A transition outside the table is rejected by trigger (`test_database_trigger_matches_the_transition_table`). | Only one step per order, so multi-step partial failure is not modelled. The generic `/actions` route still exists for non-work-order approvals and has no read-back. |
| T16 | **Signal injection.** Hostile text in `POST /signals` picks a tool, risk tier or skips approval. | Only the owner can post (guarded route). The planner matches the literal prefix `add task:` and takes the rest as a title; tool, tier and key come from code (`planner.py:22-45`). Anything else is `blocked`. Text is NFKC-normalized, control characters dropped, at most 2000 characters after normalization (`MAX_SIGNAL_LENGTH`, 422 `signal_too_long`), with a coarse 8000-character bound before normalization (generic 422) (`intake.py`, `workorders.py`). The tool needs approval whatever the text says (`test_prompt_injection_cannot_change_tool_scope_or_approval`, `test_planner_is_a_closed_set`). Responses never include arguments, keys or sealed data (`test_responses_never_carry_arguments_keys_or_sealed_data`). | The approval card still shows attacker-influenced title text if a future signal source (email, chat) feeds the owner's route; today the only source is the owner. Title is shown, never rendered as HTML (GUI rule). |
| T17 | **Dedupe collisions.** Two different requests are merged, or one request is duplicated. | `signals.dedupe_key` is unique and `work_orders.signal_id` is unique (`0011:79`, `:94`); a duplicate returns the existing order with HTTP 200 and resumes one left at `captured` or `planned` idempotently (`test_duplicate_signal_returns_the_same_work_order`; Postgres `test_duplicate_signal_is_one_work_order_in_the_database`). The same key with different text is refused: 409 `dedupe_conflict` (compared case-folded against the stored signal). | The default key is the same UTC day plus case-folded text (`intake.py`): "add task: Pay rent" twice on one day is one task by design; the same text after midnight UTC is a new one. An explicit `dedupe_key` is trusted for identity but can no longer merge different text. Coarse by choice. |
| T18 | **Work-order tampering.** Rewrite history, revive a finished order, skip approval. | `sivart_app` may update only `status, reason, approval_request_id, updated_at` and delete nothing (`GRANT` block in migration 0011); a trigger enforces the transition table, `captured` as the only initial state, `approval_request_id` changing only from NULL, and a `passed` verification row before `completed`; events are append-only even against the owner role (`test_work_orders_postgres.py`, `test_db_privileges.py`). | The owner role can still drop triggers (T12). `reason` text is a code string chosen by the service, but nothing in the database restricts its content. |
| T19 | **Cookie-based approval auth.** Approving with a browser or desktop cookie widens who can approve. | Same guard and limiters as the bearer path: signed cookie, allowed Host, allowed Origin and CSRF header on writes, generation check so sign-out ends a copied cookie (`tests/unit/test_approvals_session.py:81-135`; `test_workorders_api.py` for 401, 403, 429). | Cookie and bearer grant identical power; a same-origin XSS in the GUI can approve. The web e2e specs were not run locally (no Docker/Postgres; CI runs them); no live desktop run. Cookie is not `Secure` over `http://127.0.0.1` (ADR 0003). |
| T20 | **Unreviewed network read.** A tool that reads from a provider is allowed without approval and a model proposes it, or an `external_effect` tool is slipped onto the read list. | The `external_read` tier is allowed only for tools named in `PolicyEngine(external_read_allowlist=...)`; an unlisted one is denied (`external_read_not_allowlisted`). Each allowlist is checked at construction: names must be registered and of exactly that tier, so `external_effect`, `write_internal` and `read` tools are refused. A test asserts no tool in `proposer_registry` has this tier (`tests/unit/test_policy_external_read.py`). | No `external_read` tool exists yet; the first one (Phase 2 calendar sync) must be added to the gate registry only and to the list deliberately. The list is wiring code, not configuration. |

Known limitations reported with the backend (not new attack surface, but they bound what it protects):

- Stuck work orders are never swept; reconcile is manual (`POST /workorders/{id}/reconcile`, only after the 10
  minute lease). The executor has no handler timeout (see T14).
- A reconcile can fail a work order whose handler is still running past the 10 minute lease, because the Executor has
  no handler deadline. Documented limit; it matters for any real adapter, not for the fake one.
- Work-order summaries return the owner-typed title. This is an intentional exception to "no tool arguments in
  responses": the title is the owner's own text, shown as text only.
- Dedupe is coarse (T17). Only `create_task`, one step, one adapter (`fake`).
- `/workorders` routes share the GUI request budget (`Budget.RUN`, `apps/api/auth.py`, wired in `_mount_owner_api`), not the stricter owner
  budget used by `/approvals`; execute and cancel are therefore less throttled than approve.
- Budgets (steps, retries, cost) are not enforced anywhere, and the work-order path has no step or retry loop.

## Rules that follow

- Never widen the engine's allowlist for an external effect; it is a code error, not a setting.
- Never add a shell, browser or unrestricted file-write tool.
- Run exactly one API process and one worker.
- Treat every `proposed` item above as absent when deciding what is safe to enable.
