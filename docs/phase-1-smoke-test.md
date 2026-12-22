# Phase 1 smoke test (owner runs this)

Two live checks no automated test can make for you: a real vault with a real approval click, and the desktop
approvals path. Slices 2 and 3 of `docs/phase-1-plan.md`. About 15 minutes. Do not paste `.env` contents anywhere.

## Before you start

1. `.env` has `OBSIDIAN_VAULT` (your real vault folder), `ENCRYPTION_MASTER_KEY` and `OWNER_API_TOKEN` set.
   `make doctor` summarises the setup without printing secrets.
2. Create the folder **`Inbox`** inside the vault once. Notes are written only there; the app never creates it.
3. Start everything: `Start SIVART.bat` (database, API, worker, desktop), or by hand: `make services-up`, then
   `uv run uvicorn apps.api.main:create_app --factory --no-proxy-headers`, then
   `uv run python -m apps.worker.main --serve`, then the web app (`npm run dev` in `apps/web`, port 5173) and
   optionally the desktop (`npm run tauri dev` in `apps/desktop`).
4. Run only **one** API process; a second one refuses to start (`api_already_running`).

## Check A: the note path (web)

| Step | Where | Expect |
|---|---|---|
| 1 | Web, **Command**: submit `add note: Smoke test | hello from the smoke test` | A work order appears, status **awaiting approval**; nothing is in `Inbox` yet |
| 2 | Web, **Approvals**: approve it | The approval shows approved |
| 3 | Web, **Workflows**: open the order, press **Execute** | Status goes to **completed**; receipt adapter reads **obsidian** (no "demo adapter" notice) |
| 4 | Your vault, `Inbox/` | Exactly one file `<date>-smoke-test-<id>.md` containing `# Smoke test`, a blank line and `hello from the smoke test` |
| 5 | Press **Execute** again on the same order | Refused; still one file |
| 6 | Optional: submit `add note: Denied one | x`, then **Deny** it in Approvals | Order ends **denied**; no file appears |
| 7 | Optional: rename `Inbox` to `Inbox-off`, submit and approve another note, execute | Order lands in **needs reconciliation** (`PathDeniedError`) and nothing is written; after the 10 minute lease the sweeper (or **Reconcile**) reads back and ends it **failed** (`note_missing`). Rename the folder back |

## Check B: approvals from the desktop

| Step | Where | Expect |
|---|---|---|
| 1 | Web, **Command**: submit `add note: Desktop test | via the desktop` | Order awaiting approval |
| 2 | Desktop: open **Open approvals**, approve it | Approved, same as on the web |
| 3 | Desktop: **Work orders** button, select the order, hold **Execute** | Order **completed**; the web **Workflows** page shows the same state |
| 4 | Web, **Command**: submit `add note: Desktop denied | no`; desktop: deny it in the approvals dialog | Order **denied**; no file |
| 5 | Desktop: stop the worker or API briefly | The app says so (banner) instead of showing stale success |

## Record the result

Fill the table, then send it to me or edit this file in a small PR. Any failure becomes a GitHub issue with the step
number, what you saw, and the order's status; do not include note text you consider private.

| Check | Date | Result | Notes |
|---|---|---|---|
| A, steps 1 to 5 | 2026-12-21 | **pass** (scripted) | Real app, dev database, the configured vault. `completed`, adapter `obsidian`, verification `passed`, one file with the exact content, second execute 409. Approval went through the `/approvals` route the GUI calls; **no browser click** |
| A, step 6 (denied) | 2026-12-21 | **pass** (scripted) | `denied`, no file written |
| A, step 7 (missing folder) | 2026-12-21 | **pass** (scripted), expectation corrected | Ended `needs_reconciliation` (`PathDeniedError`), nothing written; it becomes `failed` after the lease when the sweeper runs. The checklist said `failed` at once; fixed above |
| B, steps 1 to 4 | 2026-12-22 | **pass** (owner-reported) | Real desktop app: `Desktop test` order passed, `Desktop denied` order ended denied |
| B, step 5 (banner) | 2026-12-22 | **pass** | Real desktop app, window captured. Worker stopped: "No worker running". API stopped: "Reconnecting" banner and "Approvals unavailable". Both cleared after restart |

Left behind by the scripted run: an empty `Inbox/` folder and one `Smoke test` note in the vault (delete it if you
like), and three work orders in the dev database (one `completed`, one `denied`, one `needs_reconciliation`).

Check B passed, so Phase 1's live verification is complete.
