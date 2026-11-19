# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
A single owner on one machine, using the GUI (web app plus Tauri desktop wrapper) through the working day to start and watch skill runs, approve or deny proposed actions, and review summaries. No multi-user accounts.

## Product Purpose
SIVART is a personal AI chief of staff: it plans, carries out actions the owner has authorized, and coordinates specialist systems. Today it is a development-stage system. A model can only propose a tool call; deterministic code decides, and anything with an external effect waits for the owner's approval. Success is the owner trusting what it did and being able to verify it.

## Positioning
Approval-gated autonomy: models only propose, plain code authorizes, every external effect waits for owner approval, and an append-only audit log records each step. Autonomy is added later, one reviewed piece at a time.

## Operating Context
Local-first, one owner, one machine. A separate worker executes skill runs; the GUI starts, watches and cancels them. Work orders go signal, plan, approval, execute, receipt, read-back verification. The desktop app adds a user-only Coding Agents terminal tab.

## Capabilities and Constraints
- Implemented: approval core and audit log, Overview/Skills/Runs/Approvals/Command/Workflows/Integrations/Calendar screens, `project-status` skill, work orders (demo adapter only), calendar sync and meeting prep.
- Deferred: Projects, Automations, Memory, Research, Content, Settings pages; scheduler; voice and connectors beyond calendar.
- GUI rules (from CLAUDE.md): hash routes only; never store the owner token or render report text as HTML; colours are tokens in `index.css`.
- The worker may be absent; the GUI must say so honestly rather than show a run waiting forever.

## Brand Commitments
Name: SIVART (Strategic Intelligence, Virtual Automation, Reasoning & Technology). No logo, voice or visual commitments confirmed beyond the existing app.

## Evidence on Hand
Working app in `apps/web` and `apps/desktop`; docs in `docs/sivart-os.md`, `docs/implementation-status.md`, `docs/threat-model.md`. No customers, testimonials or benchmarks exist; do not invent any.

## Product Principles
1. The owner is always the authority: nothing with an external effect happens without visible approval.
2. Be honest about state: say "absent" or "unknown" rather than imply success.
3. Show what happened and why through reason codes, never secrets, arguments or raw errors.
4. Autonomy grows in small reviewed steps; the UI should make each step legible.

## Accessibility & Inclusion
No product-specific standard confirmed; default to WCAG AA.
