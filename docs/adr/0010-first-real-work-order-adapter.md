# 0010. The first real work-order adapter

Status: accepted, 2026-12-21 (owner's instruction; builds on 0005). Implemented in PRs #90 and #94; live check A passed
2026-12-21, desktop check B still open (`docs/phase-1-smoke-test.md`)

## Context

ADR 0005 proved the work-order path (signal, plan, approval, execute, receipt, verify, reconcile) with a fake adapter
and said a real adapter needs its own design review. Today there is one work-order type (`create_task`), one step per
order (the service always uses `steps[0]`) and no effect outside the local database. Until a real adapter runs through
the path, the path is proven only against a stand-in.

## Options for the first real adapter

| Option | Blast radius | Credentials | Read-back for the verifier | Verdict |
|---|---|---|---|---|
| **Obsidian note** (`obsidian.write`, already a tool) | One Markdown file inside the approved vault | none | Read the file again through `resolve_within` and compare the content hash | **Recommended** |
| Email or message send | Irreversible, leaves the machine | provider tokens | none: a sent message cannot be read back reliably | Not first |
| Hosted task or calendar write | Remote, visible to others | provider tokens, scopes | provider API, slow and rate limited | Later; calendars are read-only today (ADR 0006) |

## Proposed decision

- Add work-order type `create_note` (closed enum, as in 0005), planned by code from `add note: <title>: <body>`-style
  text, mapped to `obsidian.write`. The planner still never names the tool, risk tier or approval rule from text.
- Keep **one step per order**. The `steps[0]` assumption stays until a second step is needed; a multi-step design
  (ordering, partial failure, per-step approval) is a separate ADR, not part of this one.
- Verifier `create_note` reads the file back by a path separate from the handler (`resolve_within` plus a hash of the
  stored text) and returns `passed`, `failed` or `inconclusive`. Never trusts the handler's return value.
- The approval fingerprint must bind the vault-relative path and content hash, so a changed payload is refused by
  the gate (the same property the fake adapter tests cover).
- Migration: extend the work-order type check constraint and add the matching trigger case; `sivart_app` gets no new
  privileges. Add the denied statements to `tests/integration/test_db_privileges.py` if any table is touched.
- Tests first, including denial paths: path escape, hostile note text, a handler that lies, a handler that writes
  then raises (reconcile by read-back, never resend), and the sweeper settling a stranded order.
- Receipts and responses report `adapter: "obsidian"`; the fake adapter stays labelled `fake`.

## Consequences

- The first real side effect is local, reversible by the owner and needs no new credentials.
- It does not prove provider credential handling or remote read-back; those wait for a hosted adapter.
- If the owner prefers a different first adapter, this ADR is rewritten before any code.

## Owner answers (2026-12-20)

1. Adapter: the Obsidian note. Accepted.
2. Folder: a fixed `Inbox/`, chosen by code. The owner creates it once; the setup docs say so.
3. Existing note: refuse, never overwrite.
4. Signal grammar: `add note: <title> | <body>`; the body is inserted as written (Markdown takes effect in Obsidian).

Accepted 2026-12-21 after the implementation plan (`docs/work-order-note-adapter-plan.md`) was built and merged.
