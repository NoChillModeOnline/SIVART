# 0009. Skill runs propose approval-gated tool calls through a proposal sink

Status: accepted, 2026-12-10 (completes the deferred step in 0004)

## Context

ADR 0004 let a skill start specialist skills as child runs, but left them read-only: a run had no way to ask for an
effect. The owner wants a sub-agent to draft something and leave it for approval, starting with a status note written
to the Obsidian vault (`obsidian.write`, an `external_effect` tool). The rules stay as they were: a model's reply is a
proposal, never an action; only `ActionGate` mints an `AuthorizedAction`; only `Executor` runs handlers; idempotency
keys come from code.

## Decision

- A skill's manifest lists the tools it may **propose** (`proposes`, pinned in the manifest hash only when non-empty,
  so older manifests hash as before). A skill calls `ctx.propose(tool, arguments)`; only `RunService` supplies a
  working one. It returns a `ProposalRef` (id, tool, `held`) and nothing else.
- `RunService` hands the call to a **`ProposalSink`**, the one thing a run can use. The sink holds no gate, sealer or
  handler. It accepts only `external_effect` tools in the gate's own registry, validates the arguments, derives the
  key in code (`run:` plus a digest of run, tool and fingerprint), encrypts the arguments with the same key the gate
  uses, and stores a row in the new `run_proposals` table. The worker never touches the gate or the approvals table.
- **Lifecycle** (enforced by a trigger in migration 0016): `held` when parked; `proposed` when the top-level run
  succeeds; `withdrawn` when the run or its parent fails, is cancelled, times out or is orphaned by a restart;
  `approved` or `rejected` by the owner; `expired` after 7 days. A closed proposal drops its ciphertext and is never
  rewritten. `approval_request_id` is set once, on approval. `sivart_app` may update only `status`, `decided_at` and
  `approval_request_id`, and has no DELETE or TRUNCATE.
- A proposal meets the gate only in the owner's `POST /proposals/{id}/approve`. The route decrypts and re-validates
  the call, checks its fingerprint, submits it to the gate (which parks an ordinary approval request and audits it),
  binds the proposal to that pending request, then records the owner's approval on the request. The owner runs it
  with the existing `POST /approvals/{id}/execute`. If the proposal was decided elsewhere meanwhile, the pending
  request is denied. Rejecting creates no request.
- Limits in code: at most 3 proposals per run; a child proposes only what its own manifest names.
- Failures are reason codes: `propose_denied` fails the run (a tool not in `proposes`, a tool that is not an
  external effect, bad arguments, over the limit). `ProposalUnavailableError` (`proposals_unavailable`,
  `tool_unavailable` when no vault is set, `arguments_unavailable` without `ENCRYPTION_MASTER_KEY`) is for the skill
  to catch, so the draft is still its result.
- First users: `status-note-drafter` (reads a repo, drafts a note, proposes one `obsidian.write` create at a fixed
  top-level path) and `project-briefing` (spawns `project-status` and `status-note-drafter`).

## Consequences

- Effects from runs always pass the owner twice: once on the proposal, once on executing the approved request. The
  approve step could later run the request too; it does not today, to keep one execute path.
- Proposals wait 7 days rather than the approval request's 15 minutes, because the owner decides whenever they next
  look; the approval request made on approval still lasts 15 minutes.
- The approve route goes through the gate's `submit`, so an approval request's `requested_by` reads `run:<id>`.
- There is no GUI for proposals yet; they are listed, approved and rejected through the owner API.
- `awaiting_approval` is still unused: a proposing run finishes and leaves its proposals for the owner.
