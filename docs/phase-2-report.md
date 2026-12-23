# Phase 2 report

Outlook sync reads several accounts and calendars through a read-only provider. The web Calendar shows saved
events with account and demo badges. Prepare starts a deterministic worker run with account, calendar and event
references. The two existing owner-only views remain the only responses that reveal provider event text.

## Evidence

- Meeting prep and runtime wiring tests cover hostile text, account isolation, disabled calendars, removed events,
  bounded dates, saved artifacts, and the absence of a model probe.
- Web Calendar regression tests cover setup, account filtering, demo badges, plain-text rendering and per-account
  errors. The browser test exercises two demo accounts, the report and removal.
- The owner still needs to run the opt-in smoke test with two real Outlook accounts. Record consent behavior,
  account isolation, token-cache encryption, and the loopback callback on the owner's machine.

Update 2026-12-22: the owner ran the smoke test with one Microsoft work account and one Google account. It passed;
results and what was not observed are in [calendar-setup.md](calendar-setup.md).

## Verification

- `make lint`, `make typecheck`, `make test`, and `make secrets` passed on Windows.
- Python: 1,889 passed, 96.74% coverage. The opt-in live Ollama evaluation and POSIX file-mode check
  were skipped. NTFS applies the user profile ACL instead of POSIX modes.
- Web: typecheck and production build passed. Vitest passed 102 tests and Playwright passed all 24,
  including sync, Prepare, reading the report and removal with two demo accounts.
- Desktop: typecheck, production build and all 294 Vitest tests passed.

## Known limits

Each sync rereads a window. Tokens persist per user and machine in one encrypted cache where supported.
A meeting in two accounts appears twice. The application hides removed events while retaining the stored rows.
Meeting prep uses opaque event references and times. Live attendee counts and agenda text are unavailable under
the current Graph scope. Throttling waits on the provider and has no shared budget across processes.
The owner-run data purge remains an open decision in ADR 0006.
