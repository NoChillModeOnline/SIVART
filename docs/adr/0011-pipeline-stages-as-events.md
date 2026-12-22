# ADR 0011: pipeline stages are run events, each with an optional model

## Status
Accepted, 2026-12-22.

## Decision
Stages are reported as ordinary `status` events on the run, not as new columns or tables. A stage's model
pick is a small per-user file beside the app-wide pick. Stages live in the shared summary function, not in
`RunService`, so a skill that needs no model has none.

## Consequences
- No migration, and older runs need no backfill: the desktop falls back to deriving stages from status.
- Four model calls per summary instead of one. Different models per stage may force the local server to
  unload and reload between stages, so skill timeouts are longer (600 s, briefing 1500 s).
- The Auditor's model review is advisory. Only code can reject a summary.
