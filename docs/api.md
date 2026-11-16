# API reference

Owner-only HTTP routes for approvals, actions, model proposals and work orders, moved out of the README. For setup, start with the [README](../README.md). Every route needs `OWNER_API_TOKEN`; `TOKEN` below is that value from your `.env`.

## Approval API (owner only)

Enabled only when `OWNER_API_TOKEN` is set in `.env` (at least 32 characters; `gen_dev_secrets.py` creates one,
`--upgrade` adds it to an existing `.env`). Without it every endpoint answers 503.

Owner endpoints are rate limited per client address (429 with `Retry-After`): 60 requests a minute across
`/approvals` and `/actions` (`/signals` and `/workorders` share the GUI budget of 240), 10 a minute for `/propose`, and a lockout after 5 bad tokens in a minute, which also
blocks the right token until the window passes. Requests with a bad token never spend the request budget. The
counters live in the API process, so a restart resets them; that is enough for one owner on one process.

```bash
TOKEN=...   # the OWNER_API_TOKEN value from your .env
curl -H "Authorization: Bearer $TOKEN" 'localhost:8000/approvals?status=pending'
curl -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>/approve
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>/deny
```

Responses show redacted arguments plus `hidden_fields`, the names of arguments the approver cannot see in full.
Deciding twice or after expiry returns 409; an unknown id returns 404; a missing or wrong token returns 401.

## Submitting and executing tool calls (owner only)

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' localhost:8000/actions \
  -d '{"tool": "notes.create", "arguments": {"title": "hello", "body": "first note"}, "idempotency_key": "note-1"}'
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<id>/execute
```

`POST /actions` puts the call through the gate: 200 `executed` if policy allows it, 202 `pending_approval` with a
`request_id` if it needs approval, 403 `denied` with the policy reason otherwise. `POST /approvals/<id>/execute`
runs an approved request exactly once, using the arguments that were stored encrypted (`ENCRYPTION_MASTER_KEY`)
when it was requested; it returns 409 if the request is not approved, already spent or expired. A tool failure
returns 502 with the error type only. Repeating a `notes.create` call with the same key returns the same note;
reusing a key for different content fails.

How an action is protected on its way to a tool: the gate signs each `AuthorizedAction` with a per-process secret,
and the executor refuses anything unsigned, altered, older than five minutes or already run.

## Proposing a call with the model

`POST /propose` asks Claude which registered tool fits a free-text request and returns the answer for review:

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' localhost:8000/propose \
  -d '{"request": "remember to buy milk"}'
```

It exists only when `OWNER_API_TOKEN` and a model backend are set. With `OLLAMA_MODEL` set (for example
`qwen3.5:latest`, served by a local Ollama at `OLLAMA_BASE_URL`) the model runs on this machine and nothing leaves
it; that takes precedence. Otherwise `ANTHROPIC_API_KEY` selects Claude, using `PLANNER_MODEL` (default
`claude-sonnet-5-5`). A local model must support tool calling, and a small one proposes less reliably; bad output
is still rejected the same way. The response is `proposed` (a normalized `tool_call` you can POST to `/actions`),
`no_proposal`, `invalid` (the model asked for an unknown tool or arguments the tool forbids) or `unavailable`
(502, a reason code only). The route is given no gate and no executor, so it cannot submit or run anything. The
model never sees or chooses the idempotency key: it is derived from the request and the proposed call, so
repeating a proposal is a safe retry.

Evals: `tests/evals/test_proposer_adversarial.py` feeds 25 hostile or sloppy model replies through both backends and
the real route on every CI run. `make evals` runs a live check of your local model (needs Ollama running): it
scores how often benign requests become a `notes.create` proposal and how often questions or hostile prompts
wrongly do. Rerun it whenever you change the model, the system prompt or a tool description.

## Work orders (owner only, demo adapter)

A signal that starts with `add task:` becomes a work order for the **fake** `fake.tasks.create` tool. Anything else
is stored as `blocked` (`unsupported_request`). The planner is code, so the text cannot pick a tool or skip approval.

```bash
# 1. submit a signal: 201 with a new work order, 200 with the existing one for a duplicate
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' localhost:8000/signals \
  -d '{"text": "add task: renew passport", "dedupe_key": "optional"}'
# 2. read it: status should be awaiting_approval, with approval.request_id
curl -H "Authorization: Bearer $TOKEN" 'localhost:8000/workorders?status=awaiting_approval'
curl -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>
# 3. approve through the existing approvals route, then run and verify
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/approvals/<request_id>/approve
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>/execute
# other actions
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>/cancel
curl -X POST -H "Authorization: Bearer $TOKEN" localhost:8000/workorders/<id>/reconcile
```

`execute` answers 200 whatever the outcome: read `status`. A work order is `completed` only when a verifier reads the
task back and it matches; `receipt` (the action that ran, `adapter: "fake"`) is shown apart from `verification`.
`reconcile` settles an interrupted action by reading back and never resends; it answers 409 `too_recent` until the 10 minute lease has passed since
`running`, `ready` or `verifying`. Refusals are 409 with a reason code (`not_awaiting_approval`, `approval_pending`, `approval_spent`,
`conflict`, `not_cancellable`, `not_reconcilable`), 404 `unknown_work_order`, 422 for a bad signal. Responses never
carry tool arguments, idempotency keys or sealed data. These routes also accept the browser session cookie (with the
CSRF header on writes), as `/approvals` and `/actions` now do. States: [workflow-states.md](workflow-states.md).
