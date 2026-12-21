# Desktop work orders: wireframe

Status: draft for owner approval, 2026-12-20. No UI code until this is approved (AGENTS.md "UI on any entry").
Design source: the web Workflows page (`apps/web/src/pages/Workflows.tsx`, `lib/workorders.ts`), reused as is.

Visual mockup: `desktop-workorders-mockup.html` (open in a browser) and `desktop-workorders-mockup.png`. It is static, uses the desktop's real colour tokens, and shows the Needs-action state with one order selected.

## Goal

See work orders and act on them from the desktop app: execute an approved one, cancel one that has not run,
reconcile a stranded one. The desktop stays a thin client of the owner API (`GET /workorders`, `GET /workorders/{id}`,
`POST /workorders/{id}/execute|cancel|reconcile`). It never sees a tool argument, key or exception message.

## Out of scope

- Submitting a signal (stays in the web app, like calendar sign-in).
- Deciding an approval: the existing `ApprovalModal` does that. This view only links to it.
- Any shell, browser or direct tool access.

## Placement

A centre-pane overlay opened from a new icon-rail button (label "Work orders", shortcut listed in `ShortcutsDialog`),
the same pattern as the Calendar overlay. Note: that pattern lives on `feat/desktop-calendar-grid` (f4601b9, not yet
merged); build this after it merges, or on top of it.

## Layout

```
+--------------------------------------------------------------------------------+
| Work orders                                  [All v]  [Refresh]   ● updated 12s |
+---------------------------------+----------------------------------------------+
| LIST                            | DETAIL                                       |
|                                 |                                              |
| [awaiting approval]  Buy milk   | Buy milk                    [awaiting approval]
|   waiting for your decision     | create_task · fake adapter                   |
|   2 min ago                     |                                              |
| ------------------------------- | Approval: pending, expires 14:20             |
| [needs reconciliation] Pay rent |   [Open approval]                            |
|   interrupted · stale           |                                              |
|   18 min ago                    | [ Execute (hold) ]  [Cancel]  [Reconcile]    |
| ------------------------------- |                                              |
| [completed]  Call dentist       | Receipt   executor · fake · 12:01            |
|   1 h ago                       | Verified  passed (create_task)               |
| ------------------------------- |                                              |
| [blocked]  send an email to bob | History                                      |
|   unsupported request           |   12:00 captured -> planned                  |
|                                 |   12:00 planned -> awaiting approval         |
+---------------------------------+----------------------------------------------+
```

- **List (left):** newest first, one row per order: status badge (text label always; colour only reinforces it),
  title (or the planner's refusal reason for `blocked`), reason text, relative time, a `stale` badge when an
  in-flight order has not moved for the web app's threshold (`isStale`). Filter select: All, Needs action
  (awaiting approval, needs reconciliation, ready, running, verifying), Finished.
- **Detail (right):** title, type and adapter (a `fake` adapter is always labelled "fake" or "demo"), approval status
  with an "Open approval" button that opens the existing `ApprovalModal`, the action row, receipt, verification and
  the history list. Titles and reasons render as text nodes, never as HTML.
- **Narrow window:** the detail replaces the list with a Back button.

## Actions

| Button | Shown when | Behaviour |
|---|---|---|
| Execute | order awaiting approval and its approval is approved (`canExecute`) | `HoldButton` (press and hold), so it cannot fire by accident |
| Cancel | captured, planned, awaiting approval, ready, blocked (`canCancel`) | Two steps: "Cancel" then "Confirm cancel" / "Keep it", with the note "Cancelling stops future steps. It does not undo an action that already ran." |
| Reconcile | needs reconciliation, running, ready, verifying (`canReconcile`) | One click. Reads the effect back; never resends. A `too_recent` answer shows "A handler may still be running; try again after the 10 minute lease." |

A refused action keeps the order on screen and shows the reason in a `role="alert"` line. Buttons are disabled
while a request is in flight.

## States

| State | What the owner sees |
|---|---|
| Loading | Skeleton rows; no sample data |
| Empty | "No work orders yet. Submit one from the web app (Workflows)." |
| Fetch failed, earlier data held | The list stays, with a "Stale: the last refresh failed (reason)" notice |
| Fetch failed, no data | Error notice with the reason code text, and Retry |
| API unreachable | The existing `ConnectionBanner` handles it; the view shows the same reason text |
| 401 | Same sign-in path as the rest of the desktop app |

## Reason text

Rust passes reason codes only (`reason_for`, `DETAIL_CODES`). Codes to add for this view: `not_awaiting_approval`,
`approval_pending`, `too_recent`, `not_cancellable`, `not_reconcilable`, `unknown_work_order`. The TS side maps each
to a sentence in `lib/reasons` (shared wording with the web app's `reasonText`).

## Accessibility and style

- Keyboard: the list is plain buttons in a list, each reached with Tab and opened with Enter or Space; the rail button closes the overlay (Escape is the double-tap emergency halt, so it is not used); every button reachable by Tab.
- Status is never colour-only. 12px type floor. Colours are the tokens in `index.css`; no new colours.
- Polling: every 5 s while the overlay is open and the window is focused, paused otherwise.

## Tests planned (written first)

Vitest: list render and filter; each button's visibility per status; hold-to-execute; two-step cancel; refused action
shows its reason; stale notice; empty and error states; hostile title renders as text. `cargo test`: id and status
validation, the new reason codes, no body text leaks.

## Questions for the owner

1. Is a centre-pane overlay (like Calendar) right, or should work orders live in the right-hand pane?
2. Should Execute be hold-to-activate (proposed) or a normal button plus confirm, like Cancel?
3. Should the icon rail show a count badge for orders needing action?
