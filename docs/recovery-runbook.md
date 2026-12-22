# Recovery runbook

Status: 2026-11-10 (updated for work orders; the reconcile route is tested with a real hard kill between the note write and the
receipt, and with simulated crashes elsewhere). Operator steps for the dev-stage stack (Postgres in Docker; API, worker and GUI on the host).
Single owner, single machine. Not a production runbook. Every command below exists in `Makefile`, `README.md` or
`docs/sivart-os.md`, except where marked **not in repo**. Do not paste `.env` contents into tickets or chat.

Rules that apply to every step:

- Exactly one API process and one worker. A second worker exits with code 3 and a second API process refuses to start
  (`api_already_running`); both cannot take their advisory lock. The API also refuses to start when the database is
  unreachable (`api_lock_unavailable`): start Postgres first (`make services-up`). If the API will not start, check for a stale process
  holding the database connection (a hard-killed API frees the lock when Postgres notices the connection is gone).
- After a crash mid-effect: **look, do not resend.** Reconcile by read-back; never re-submit the same action to
  "make sure".
- Windows: use `127.0.0.1`, not `localhost`, in URLs and in `OLLAMA_BASE_URL` / `DATABASE_URL`. `localhost` can
  resolve to `::1` first and hang or fail. `make` needs Git Bash or WSL; otherwise run the underlying `uv run ...`
  commands from the Makefile.

## Quick health check

```bash
make doctor                         # uv, python, node, docker, .env present, compose services, disk
curl http://127.0.0.1:8000/health/live
curl http://127.0.0.1:8000/health/ready     # 200 only when Postgres answers
```

## Restart the API

```bash
# stop the running uvicorn (Ctrl+C), then:
uv run uvicorn apps.api.main:create_app --factory --no-proxy-headers
```

- Keep `--no-proxy-headers`; without it a local caller can pick its own client address and dodge the lockout.
- A restart **ends every browser and desktop session** and **resets the rate-limit and failed-login counters**
  (in-memory). The web app asks you to sign in again; the desktop app renews itself from `.env` if it can.
- The sealer key is per process, so any `AuthorizedAction` not yet executed is void after a restart. Approved but
  unexecuted requests stay `approved` in the database; run `POST /approvals/<id>/execute` again to spend them
  (within their expiry), or let them expire.

## Restart the worker (only one)

```bash
uv run python -m apps.worker.main --serve
```

- Exit `0` stopped normally; `2` no `DATABASE_URL`; `3` another worker holds the lock
  (`packages/runs/worker.py:32`, `apps/worker/main.py`). Exit 3 means a worker is already alive: find and stop it
  instead of starting another. A lock held by a dead connection frees itself when Postgres closes the session.
- On start the worker fails every run still `running` or `cancelling` with reason `worker_restarted`
  (`packages/runs/service.py:287`). That is expected after a crash; the run did not finish, and an effect inside it
  is unknown (see "Crash mid-effect").

## Stuck runs and orphans

1. Open the Runs page (`/#/runs`) or `GET /runs`. A run `running` with no live worker is an orphan.
2. Start the worker once. Startup recovery marks it `failed` / `worker_restarted`. Do not edit rows by hand; the
   app role cannot, and the owner role bypasses safety triggers.
3. A run stuck `queued`: no worker is running. Start one (`uv run python -m apps.worker.main --serve`). The desktop
   banner ("No worker running: runs will wait"), the web top bar chip ("Worker: not running") and `GET /status`
   (`worker: absent`) say the same. If they say `unknown`, the API could not check (database down?): see "Docker or
   Postgres down". The DAG pane in the desktop is derived from the newest or selected run's status, so a queued
   run shows Scanner as waiting, not as running.
4. A run that will not stop: `POST /runs/<id>/cancel`; to stop everything, `POST /runs/stop-all`
   (`apps/api/runs.py:156,165`). A `git` command already started may finish (20 s limit).
5. Re-run by starting a new run. Do not reuse the failed one.

## Expired approvals

- The API sweeps stale `pending` and `approved` rows to `expired` every 300 s while it runs
  (`apps/api/main.py:62,107`); listing `GET /approvals` also expires them first. Expired rows drop their encrypted
  arguments and free the idempotency key, so the same call can be requested again.
- If the API was down, just start it; the next sweep or list call catches up. Nothing executes in the meantime:
  expiry is also checked in code at approve and consume time.
- Default lifetime is 15 minutes (`packages/policy/gate.py:32`).

## Crash mid-effect (reconcile, never resend)

Situation: the process died after an external effect may have started. Today the tools are internal
(`notes.create`, `obsidian.write`) or the fake demo adapter, so the check is local; the same rule governs future
adapters.

1. Find the approval: `GET /approvals?status=consumed` (or `failed`). A `consumed` request with no matching
   `execution_succeeded` audit row is an interrupted effect. It is never reopened by design.
2. Read back the target directly: for `notes.create`, look for the note; for `obsidian.write`, look at the vault file.
   Handlers are idempotent on the key, so one effect at most exists.
3. Effect present: nothing to do; record it in your notes. Effect absent: ask for the action again. The gate issues
   a fresh approval because `failed`/`expired` free the key; a `consumed` row with the same key replies
   `already_executed`, so use a new request (new key) only after confirming no effect exists.
4. Never approve "the same thing again" to be safe before step 2.

This procedure is manual and covers direct `/actions` calls. For **work orders** use the next section.

## Stuck work orders (reconcile, never resend)

Work orders (`workflow-states.md` section 3) have a reconcile route. A background sweeper reconciles stranded
orders every 5 minutes (read-back only, after the lease). If one is still stuck, look for it yourself:

```bash
curl -H "Authorization: Bearer $TOKEN" '127.0.0.1:8000/workorders?status=running'
curl -H "Authorization: Bearer $TOKEN" '127.0.0.1:8000/workorders?status=needs_reconciliation'
curl -X POST -H "Authorization: Bearer $TOKEN" 127.0.0.1:8000/workorders/<id>/reconcile
```

- `running`, `ready`, `verifying` or `needs_reconciliation` after a crash: call `reconcile`. For the first three it
  answers 409 `too_recent` until 10 minutes (`DEFAULT_RUNNING_LEASE`) have passed since the order's last move; a
  handler may still be writing, but the executor stops waiting for a handler after 2 minutes (reason
  `handler_timeout`; the order goes to `needs_reconciliation`), well before the lease. A handler in a thread cannot
  be killed, only abandoned, so read-back decides what happened. Then:
  - `ready` with its approval still `approved`: the order goes back to `awaiting_approval`
    (`returned_before_run`); nothing was sent. Run `execute` again if you still want it.
  - otherwise it reads the effect back and never calls the tool again: found -> `completed` (receipt source
    `reconciled`), not found -> `failed`, unreadable -> `needs_reconciliation`; retry later.
- `captured`, `planned`: submit the same signal again to resume it, or cancel. `blocked`, `awaiting_approval`: no
  effect has happened; cancel with `POST .../cancel` (it denies the approval first).
- A denied or expired approval turns an `awaiting_approval` order `denied` on `execute` or on the next `GET`.
- Do not spend a work-order approval with `POST /approvals/<id>/execute`: it answers 409 `work_order_approval`. Use
  `POST /workorders/<id>/execute`. If an approval was consumed by something else, `execute` moves the order to
  `needs_reconciliation` (`approval_consumed`).
- For `add task:` orders the adapter is the fake demo one (`fake.tasks.create`), so "the effect" is a row in `fake_tasks`.
- For `add note:` orders "the effect" is a file `Inbox/<name>.md` in the vault. Reconcile reads it back and compares its
  SHA-256; found and equal completes the order, missing fails it (`note_missing`, for example when `Inbox/` does not
  exist: create the folder and submit the note again), a different note fails it (`note_mismatch`) and is left untouched.
  Never create or edit the file by hand to make a stuck order pass.

## Rotate `OWNER_API_TOKEN` (ends all sessions)

1. Generate a new value of at least 32 characters in your password manager. Do not reuse the old one.
2. Edit `.env` (do not print it): replace `OWNER_API_TOKEN`.
3. Restart the API. The session key derives from the token, so every cookie is invalid at once.
4. Restart the desktop app or sign in again in the browser with the new token. The desktop reads the token from
   `.env` to sign in; the web app needs it typed once.
5. Update any script or `curl` that sends the bearer. If the old token may have leaked, also check `audit_log` for
   approvals decided after the suspected time.

<!-- pragma: allowlist secret --> Other secrets: `uv run python scripts/gen_dev_secrets.py --upgrade` only *adds* settings newer than your `.env`;
it does not rotate existing values. Changing `POSTGRES_PASSWORD` after the volume exists does not change the stored
password (README Troubleshooting); `ENCRYPTION_MASTER_KEY` changes make live sealed arguments unreadable
(`arguments_unreadable`), so rotate only with no pending approvals.

## Backup and restore

What to save: the Postgres data, `ARTIFACT_ROOT` (default `var/artifacts`, run reports), your `.env` stored separately
and securely, and **`ENCRYPTION_MASTER_KEY` on its own**. A dump holds the sealed arguments of approvals as ciphertext;
without the key they cannot be opened after a restore (only pending approvals are affected).

```bash
make services-up
make backup          # uv run python -m scripts.db_backup [--out FOLDER]
make restore-check   # proves the newest dump restores; never touches the live database
```

- `make backup` runs `pg_dump -Fc` inside the Postgres container with the container's own `POSTGRES_USER` and
  `POSTGRES_DB`, so no password passes through the script. The dump goes to `%LOCALAPPDATA%\SIVART\backups` on
  Windows (`$XDG_STATE_HOME/sivart/backups`, else `~/.local/state/sivart/backups`, elsewhere), named
  `sivart-<UTC time>.dump`. The script refuses a folder inside the repo or an approved root, deletes a failed or
  empty dump, and prints only the path and size. A dump holds calendar text, so keep it private; copy `ARTIFACT_ROOT`
  alongside it yourself.
- `make restore-check` restores the newest dump (or the one you name) into a new scratch database, compares the Alembic
  revision and every table's row count with the live database, then drops the scratch database, also on failure.
  Run it right after a backup: rows written in between show up as differences, named by table only.
  The `sivart_app` role (migration 0002) must exist in the cluster.
- **Drill 2026-12-20/21 (Windows, Docker Postgres 17):** backup 76 KiB; restore check passed: revision `0017`, 17
  tables matched; no scratch database left behind.

Restoring over the live database stays a manual step, by design (the script cannot do it):

```bash
make services-up
docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists < <dump>
make migrate        # brings the schema to head and re-sets the app role's password from .env
```

Restoring with the owner role can bypass the append-only triggers; keep dumps private. Prune old run reports with
`uv run python -m scripts.prune_artifacts --days 90` (dry run) and add `--apply` to delete; history rows stay.

## Erase a disconnected calendar account

Disconnecting only hides an account's stored rows. To erase them (events, calendar list, fetch history and the
connection row with its email) for every disconnected account:

```bash
make backup                            # only if you may want it back; the dump holds calendar text
make calendar-purge                    # dry run: counts only
make calendar-purge PURGE_ARGS=--apply
```

It runs as the database owner inside the Postgres container, in one transaction, and leaves `audit_log` alone (no
event text is in it). Older backups still hold the erased rows; delete those dumps if they must go too. A failure
prints a reason code (`docker_not_found`, `query_failed`, `unexpected_output`) and changes nothing.

## Docker or Postgres down

```bash
make doctor                 # docker NOT RUNNING? start Docker Desktop first
make services-up            # starts postgres and waits until healthy
make logs                   # follow container logs
```

- `/health/ready` returns non-200 until Postgres answers; the worker logs the error type and retries, it does not
  exit (`packages/runs/worker.py:71-73`). Wait, then confirm with `make doctor`.
- Data lives in the named volume `postgres_data`; `make services-down` keeps it. Never remove the volume unless you
  mean to delete everything.
- Port 5432 busy: change `POSTGRES_HOST_PORT` in `.env` (README Troubleshooting).
- After a long outage, restart the worker once so orphan recovery runs.

## Ollama down or cold

- With `OLLAMA_MODEL` unset, runs use the first chat model Ollama has installed (re-checked every few seconds, so an Ollama
  started later is picked up). Set `OLLAMA_MODEL` to pin one. `/propose` needs it set.
- Runs still succeed without a model, with a deterministic summary that says so (`docs/sivart-os.md`). `/propose`
  returns `unavailable` (502, reason code only).
- First call after a load can exceed the timeout: the live eval hit a 180 s `ReadTimeout` on a cold model and
  passed on rerun (2026-11-10). Warm the model once, then retry.
- `OLLAMA_BASE_URL` must be plain `http` on loopback or Ollama is treated as off
  (`packages/core/settings.py:116-118`); on Windows set it to `http://127.0.0.1:11434`. Restart the API and worker
  after changing `.env`.
- Model not installed: the router tries `OLLAMA_FALLBACK_MODELS` in order. Fallback tool-calling is
  configured-but-unverified. Do not pull models unless you decide to.
- Re-run `make evals` after changing the model, prompt or a tool description.

## Outlook sign-in (calendar)

- **Status first.** `GET /integrations/outlook` (owner only) says whether Outlook is configured, whether the callback
  listener is running and why not, whether tokens are kept encrypted on disk (`cache_persisted`), each account's
  state, and how recent sign-ins ended. Nothing in it is a token.
- **Lost or unreadable token cache** (new machine, deleted file, platform key lost): nothing is lost but the sign-in.
  Accounts show `expired`; add the account again with `POST /integrations/outlook/sign-in`. Stored events stay.
- **`cache_persisted` is false** where you expected encryption: the platform offers no protected store (headless
  Linux), or `OUTLOOK_TOKEN_CACHE_DIR` points inside the repo or an approved folder (the API logs
  `outlook.cache_location_refused` and keeps tokens in memory). A restart then means signing in again. Fix the folder or
  accept it; do not look for a plaintext option, there is none.
- **`sign_in_unavailable`**: the callback listener is not running. If the reason is `port_unavailable`, something
  else holds the port in `OUTLOOK_REDIRECT_URI` (default 8765); stop it or pick another port, **and register the
  new redirect URI in the Entra app manifest** (Microsoft ignores the port for a loopback address but matches the
  path), then restart the API. The API starts either way.
- **`consent_required` or a sign-in that "did not complete"**: the browser page is deliberately plain and does not say
  why. Read the sign-in attempts in the status. `consent_required` means your tenant blocks users from consenting to
  the app: an admin must approve it, or use an account in your own tenant.
- A restart drops a sign-in that was in progress (it lives in the process): start it again.
- Never paste the redirect address from the browser into a ticket or chat: it holds a one-time sign-in code.
- **Removing an account** (`DELETE /calendar/connections/{id}`) forgets the tokens first, then marks the
  account disconnected. `sign_out_failed` (503): the tokens could not be removed, so the account stays connected;
  try again. `store_unavailable` (503) after tokens went: the account still shows connected with no token and its next
  sync ends `expired`; repeat the removal once the database is back, it is safe. `outlook_not_configured` (503): the
  token cache cannot be reached while `OUTLOOK_CLIENT_ID` is unset, so set it and restart before removing an Outlook
  account. Events are hidden, never erased.
- **`sync_in_progress` (409)**: a sync of that account is already running (another click or tab). Wait for it; it
  needs no action. **`sync_inconclusive` (503)**: the sync may have changed events but could not be recorded; sync
  again with the same key to read the answer back or a new key to run it again.

## When none of this fits

Stop the worker, leave Postgres running, and do not hand-edit rows. Read `audit_log` and `run_events` (append-only)
to reconstruct what happened, then decide with the owner.

## Calendar and meeting prep

When a month looks empty or stale, open Integrations and check the account's status and last load.
Verify the calendar is turned on, then press **Refresh** on the Calendar page. An account that says
**Sign-in expired** or **Permission needed** needs **Reconnect**; the other accounts keep working.
Meeting prep reads the months already loaded; open the month on Calendar first. Read the report on
the run page and find the source event on Calendar by account and time.

Migration 0015 replaced the Phase 2 calendar tables and cannot be downgraded: back up the
database before upgrading, and restore that backup to go back.
