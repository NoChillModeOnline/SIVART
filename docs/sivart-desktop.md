# SIVART desktop (Tauri)

`apps/desktop` is a native shell (Tauri 2, React 19, Vite, Tailwind 4) over the same local API that
`apps/web` uses. It adds a dense three-pane layout, a pipeline graph, a Monaco diff viewer, an xterm
output pane and an approval modal.

## How it differs from the original brief

The brief had Rust spawn processes and write patches. That would bypass `ActionGate`, so the Rust
side is a thin client of the owner API instead:

| Command | Behaviour |
|---|---|
| `connect(token)` | Logs in once; keeps only the session cookie in memory. Base URL must be loopback `http`. |
| `spawn_subagent` | `POST /runs` for a registered skill. The API validates skill and input. |
| `halt_all_agents` | `POST /runs/stop-all`. There are no local child processes to freeze. |
| `read_project_context` | Metadata only for the files in `SIVART_CONTEXT_FILES` (plain names; default `CLAUDE.md`, `ARCHITECTURE.md`, `GEMINI.md`); only inside `SIVART_APPROVED_ROOTS`; symlinks not followed. |
| `apply_file_patch` | Always refused (`denied_use_approved_run`). Writes happen only through an approved run. |
| `emergency_halt` | Stops all runs, `DELETE /session` (revokes every session server-side), drops the local client and pollers. Local teardown happens even if the server is unreachable. |
| `decide_approval` | `POST /approvals/{id}/approve` or `deny`. |

HUD readings: CPU, memory and network come from the `sysinfo` crate (`system://stats`, every 2 s);
FPS and TPS are measured in the webview. No placeholder numbers outside demo mode.

Events: `agent://stdout` (run event text), `agent://state-transition`, `mcp://server-status`, polled
from the API. Skills do not report SPWA stages yet, so the stage shown is derived from run status
(`poll.rs::map_status`); replace it when the runtime emits real stage events.

## Behaviour worth knowing

- Connection: the top bar shows Connected, Reconnecting or Connect. If the API stops answering (a restart),
  the app keeps its session and retries by itself. If the session itself ended (a restart revokes cookies),
  polling stops and the sign-in dialog reopens with an explanation. The token is never stored.
- Approvals: pending requests show a count in the top bar, a plain-language summary, the argument names (hidden
  ones marked) and a live expiry countdown; Approve is disabled once expired. "Decide later" hides the dialog
  without deciding; a new request brings it back.
- Terminal: per-run filter, timestamps, pause (output keeps being recorded), copy as plain text, clear.
- DAG: a run that reports its stages (`project-status`, `status-note-drafter`; see `docs/specs/dag-stages.md`) is
  drawn from those reports, with the model used on each node. Any other run, and a run that finished before the app
  opened, is inferred from run status, where Planner reads "not reported". It shows **one run**: the one selected in
  the Runs tab, else the newest, so one run's colours never carry over to the next. A stage still "running" on a run
  that has stopped is drawn as failed. The pane's counts that are not reported show a dash.
- Models: the Local model panel picks the model for every run, and "Per pipeline stage" can give Scanner, Planner,
  Worker or Auditor its own.
- Worker banner: only a worker moves a run out of `queued`. When `GET /status` says none is running, a banner above
  the DAG and in the Runs tab says "No worker running: runs will wait" and shows the documented command
  (`uv run python -m apps.worker.main --serve`); the app never starts it. If the API cannot say, a quiet "worker status
  unknown" shows instead, never the advice. The Rust side reads `/status` every 10 s (`worker://state`).
- Run list failures: if refreshing the list fails (rate limit, expired session, an odd answer) the last rows stay
  on screen with "Run list not refreshed: <reason>", and with no rows it says "Could not load the runs", never
  "No runs yet" (`run://list-state`).
- Layout: panel sizes and the context pane's open state are remembered. Below 1100 px wide the context pane
  folds away and the right column hides; the top bar drops lower-priority telemetry as it narrows.
- Themes (Dark, Light, High contrast) from the rail or the palette; Monaco and the terminal follow. `?` lists
  shortcuts and F6 / Shift+F6 move between panes. Animations and transitions are off when the OS asks for
  reduced motion.
- Look and feel: IBM Plex Sans for text and JetBrains Mono for figures, bundled with `@fontsource` packages
  (the app's CSP forbids remote fonts and it must work offline; these are the only two added dependencies).
  Depth comes from raised, lightly translucent panes with a lit top edge, a stage-coloured title wash per pane,
  a perspective floor grid, and a soft glow tied to each theme. 3D effects: pointer tilt with a moving highlight
  on pipeline nodes and stat tiles (`useTilt`), keycap-style buttons, a bevelled gauge knob, a slowly turning
  brand ring and a leaning entrance for panes. A depth field of stars drifts toward you behind the panes (a 30 fps
  canvas that pauses when the window is hidden and scales with the theme's glow), the floor grid and backdrop shift
  against the panes as the pointer moves, glowing packets travel along pipeline edges while data flows, and
  dialogs and toasts pop out in perspective over a blurred backdrop. Everything animates `transform` and `opacity` only, and all motion
  and tilt switch off when the OS asks for reduced motion.
- 3D pipeline view: the DAG pane has a 2D / 3D switch (remembered). 3D is a three.js scene: four glowing stage
  solids on a curving column, joined by edges that carry packets while data flows; colour and pulse follow each
  stage's status (violet while it waits on you, crimson on failure); the scene swings with the pointer. It reads
  the same store as the 2D view. `three` (plus `@types/three`) is the one added dependency for this: WebGL by
  hand is not reasonable, and it is loaded as its own lazy chunk (about 135 kB gzipped) only when 3D is chosen.
  With no WebGL it says so and the 2D view stays available; reduced motion draws one still frame and redraws on
  change; it pauses when the window is hidden and frees every GPU object on unmount.
- Tray: the icon gets a dot (amber running, violet approval needed, crimson failed) and a matching tooltip.
- Project pane: the folder list comes from the API's own `REPO_ROOTS` (`GET /roots`, owner-only), and on
  connecting the app moves to one if the current folder is outside all of them. Two checks show what is
  missing: the API's `REPO_ROOTS` (runs) and the app's `SIVART_APPROVED_ROOTS` (context files).
- Runs tab (bottom pane): history with status and duration, the selected run's text report (first text
  artifact, capped, shown as plain text) and Retry for failed runs. A finished run raises a toast; failures
  persist until dismissed and add a "N failed" badge to the top bar until the Runs tab is opened. The first
  list after connecting is history and raises nothing.
- Run button (top bar, or palette "Start a run"): offers the API's skills with fields from their input
  schema; the API validates skill and path (`REPO_ROOTS`). The terminal shows run output only; it is not a shell.
- Every run first seen after connecting is streamed from its first event, even one that finished between
  2 s polls. Runs already finished when you connect are history and are not replayed.
- The project's `origin` remote is read from the repo config as text (no git process, no network), reduced to
  a credential-free https URL, and shown with a Copy button. It is never rendered as a link.

- There is no approval bypass: the trust/bypass switch was removed (see "Approvals sign-in fix and honesty pass"
  below). Every approval is decided by the owner through the API.
- `Ctrl/Cmd+K` opens the palette. Double `Esc` (within 400 ms) halts all runs. The UI flips to halted
  first, then tells the backend; if the backend is unreachable the top bar says so.
- Tray menu: Show, Halt all agents, Quit. Global shortcut `Ctrl/Cmd+Shift+Space` shows the window.
- Agent-streamed widgets are validated JSON rendered as React elements: no HTML, no iframe.
- Outside Tauri (`npm run dev`) a simulated feed drives the UI.

## Commands

```bash
cd apps/desktop
npm install
npm run typecheck && npm test && npm run build
cd src-tauri && cargo test
npm run tauri dev            # native window against a running API (see README: uvicorn apps.api.main:create_app --factory)
npm run tauri build -- --debug
```

Set `SIVART_APPROVED_ROOTS` (path list) and optionally `SIVART_API_URL` before launching. If the environment lacks
them, the app reads `SIVART_APPROVED_ROOTS` (falling back to `REPO_ROOTS`) from the repo `.env` it finds (or
`SIVART_ENV_FILE`). `.\scripts\desktop-dev.ps1` also copies those non-secret keys into the environment and runs
`npm run tauri dev`.

The API address is `SIVART_API_URL` from the process environment if it is set and non-empty, else from `.env`,
else `http://127.0.0.1:8000`. The environment beats `.env`, so a stale shell variable can point the app at the wrong
port. The connect dialog therefore shows the address in use and where it came from ("SIVART_API_URL in the
environment", "SIVART_API_URL in .env" or "default address"), and "not reachable" names that address. An address
that is not plain http to this machine is refused and is not shown.

### Owner token from `.env`

On launch the app signs in with `OWNER_API_TOKEN` from the repo's `.env`, so you do not paste it each
time. The Rust side finds the nearest `.env` that sits beside a `pyproject.toml` (searching up from the
working directory and the executable; `SIVART_ENV_FILE` overrides), signs in with `OWNER_API_TOKEN` and drops
it. The only other keys it reads hold no credentials: `SIVART_API_URL`, `SIVART_APPROVED_ROOTS` (falling back
to `REPO_ROOTS`) and `SIVART_CONTEXT_FILES`. If a key appears more than once, the last non-empty value wins, as
it does for the API. The token is never sent to the web view, logged or
returned: the UI only learns whether a token exists and the file's path. If the session later ends (an API
restart revokes cookies) it renews itself the same way; the dialog appears only if that fails or `.env` has no
token, and pasting a token still works. Other secrets in `.env` (model API keys) are for the API and worker,
which read `.env` themselves; the desktop never touches them.

## Performance

Effects level (Full, Balanced, Off), graphics chip (High, Default, Low) and "Switch to Balanced on battery" live in
the Performance dialog (gauge button in the rail, or the command palette) and are remembered in `localStorage`.
The OS reduce-motion setting always wins. Every effect asks `may(feature)` (`src/lib/perf.ts`) at the moment it
runs, so a change applies at once.

- Defaults: Balanced and Default chip. Full: starfield, pointer parallax and tilt, floor drift. Balanced: status
  animation only, and the 3D view is capped at about 30 fps with a pixel ratio of 1 (`renderBudget` in
  `src/lib/perf.ts`). Off: flat and still.
- Idle (window hidden, or unfocused for 4 s): the starfield stops, decorative CSS animation pauses, the 3D view
  drops to about 10 fps and the FPS probe stops. Status animation keeps its meaning.
- The backdrop moves with `transform`/`translate` only (GPU-composited). Pointer parallax is module state, not a CSS
  variable on the root. FPS is sampled in one-second bursts every five seconds. The top bar's live numbers are
  their own component, so a sample does not re-render the bar.
- GPU: xterm uses `@xterm/addon-webgl` (DOM renderer fallback on failure, context loss, or when the chip choice is
  Low), Monaco's diff editor uses its default renderer (no extra WebGL context), the window passes `--enable-gpu-rasterization --enable-zero-copy` to
  WebView2, and the 3D view takes `powerPreference` from the graphics-chip choice. `--ignore-gpu-blocklist` is
  deliberately not set: it forces acceleration on drivers Chromium blocklists for bugs. To pin the whole app to the
  fast GPU, use Windows Settings, System, Display, Graphics, and set `sivart-desktop.exe` to High performance.
- New dependency: `@xterm/addon-webgl` (exact pin, same release line as `@xterm/xterm`), for GPU text rendering
  in the terminal. `npm audit` is clean.

### Known advisory: glib (RUSTSEC-2024-0429)

`cargo audit` ignores RUSTSEC-2024-0429 (`.cargo/audit.toml` in `src-tauri`). The vulnerable `glib` 0.18 comes only
through Tauri's Linux GTK3 stack, is not compiled into the Windows app, and is never called by our code. The
patched glib 0.20 needs a gtk release that no stable tauri, tao or wry supports yet. Remove the ignore once Tauri
moves to gtk-rs 0.20 or later, or Tauri 3 is stable.

## Voice

Reports can be read aloud with the web view's built-in speech synthesis (Windows voices, offline, no keys, no
new dependency). The run report has a Speak/Stop button, and the command palette toggles "Read reports aloud"
(speaks each report once as it arrives). `src/lib/speech.ts` strips code, links and Markdown symbols first and
caps the length. Speech is output only: it cannot approve or run anything. Settings are remembered in
`localStorage` (`sivart.voice`).

### Natural voice (Chatterbox)

With `VOICE_TTS_URL=http://127.0.0.1:4123` in `.env`, the Speak button (and auto-read) uses a local Chatterbox
text-to-speech server instead of the Windows voices. The web view asks the Rust `speak_text` command, which
calls the API's `POST /voice/speak`; the API sends the cleaned text to Chatterbox (OpenAI-compatible
`/v1/audio/speech`, WAV) and the audio plays in the web view (`media-src blob:` in the CSP). The address must be
plain http to this machine, so the text never leaves it. Reports are cut at 3000 characters, Chatterbox's limit.
Voice is `VOICE_TTS_VOICE` (default `alloy`, the server's default voice; a voice saved on the server also works).
If the server is off or fails, the built-in voices read the report instead, and "not configured" is remembered
until the app restarts.

The server is yours to run; SIVART never starts it. `docker/chatterbox/` builds
[travisvn/chatterbox-tts-api](https://github.com/travisvn/chatterbox-tts-api) at a pinned commit, needs an NVIDIA
GPU with about 5-7 GB of free video memory, and binds port 4123 to `127.0.0.1` only (the server has no login).
Start it only when you want voice and stop it after:

```
docker compose -f docker/chatterbox/compose.yaml up -d --build   # first time: build, then the model downloads
docker compose -f docker/chatterbox/compose.yaml stop            # stop, frees the GPU
docker compose -f docker/chatterbox/compose.yaml start           # start again
```

Why not upstream's own compose files: they install setuptools unpinned, and setuptools 82 removed `pkg_resources`,
which the audio watermarker (`resemble-perth` 1.0.1, its last release) imports. Perth hides that import error, so
the model fails to load with `'NoneType' object is not callable`. `docker/chatterbox/Dockerfile` pins setuptools
80.10.2 and stops the build if the watermarker still can't load (`tests/unit/test_chatterbox_container.py` keeps
the pin). If you already run a container built from an upstream clone, stop it first so port 4123 is free
(`docker compose -f docker/docker-compose.uv.gpu.yml down` in that clone; its model cache is a separate volume, so
the model downloads once more).

### Speaking to the app

A mic button beside each text field in the Run dialog records up to 30 s (click to start, click to stop).
The web view sends the raw audio to the Rust `transcribe_audio` command, which forwards it to the API's
`POST /voice/transcribe`; the API transcribes it locally with faster-whisper (MIT) and returns plain text. The
words only fill the field, so you read and edit them and press Run yourself: voice cannot start, approve or
run anything. Audio stays in memory (never written or logged) and never leaves this machine. Rust still
spawns nothing and returns only reason codes.

Setup, once:

1. `uv run python scripts/fetch_stt_model.py` downloads the `base.en` model (about 150 MB). The API itself never
   downloads anything; without the model the mic button reports `model_missing`.
2. Set `VOICE_STT_MODEL=base.en` in `.env` and restart the API. Unset means voice input is off (`voice_off`).
3. Allow the microphone for desktop apps in Windows Settings, Privacy, Microphone.

New dependency: `faster-whisper` (MIT; brings CTranslate2, PyAV, onnxruntime, Hugging Face Hub). It is the only
free, local, CPU-friendly speech-to-text engine that needs no key. `make audit` is clean.

## Integrations (calendar accounts)

The rail's calendar button (or the command palette, "Open integrations") opens the Integrations screen: Outlook setup
state (the API's setup steps while sign-in is not configured; the sign-in return address and token cache once it is),
every calendar account with its kind, status, a **Demo** badge for sample accounts, last sync and last good sync (or
"Never synced"), **Sync now**, per-account calendar switches (loaded when you expand them) and **Remove** (asks first).
It asks the API for two small reads when opened and then every 10 seconds, and not at all while closed. If a refresh
fails, the last data stays on screen and is marked as possibly out of date.

- **Adding a Microsoft account is done in the web app** (`<API address>/#/integrations`), because it needs your browser.
  The desktop shows that address as text with a Copy button; it is deliberately not a link, and the desktop has no
  calendar sign-in command or general browser-opening capability.
- **Demo accounts** (sample data, clearly badged) can be added here only when the API reports
  `demo_accounts_enabled` (`DEMO_CALENDAR_ENABLED=true`); the button is never guessed from a refused request.
- **Sync now** sends a fresh idempotency key on every press. A provider rate limit pauses the button for the time
  Microsoft asked for (at most an hour); the API's own 429 pauses it 60 seconds (Rust does not pass headers on).
- Labels and calendar names come from outside and are rendered as text only.
- **Error codes.** Rust normally reports only the HTTP status as a reason code. For these screens it also forwards the
  API's `{"detail": "<code>"}` when the status is 403, 404, 409, 422 or 503 **and** the code is an exact entry of the
  fixed list `DETAIL_CODES` in `src-tauri/src/api.rs` (read from at most 512 bytes of the body). Free text, unlisted
  codes and anything on a 401 are never forwarded. Known limit: an unlisted `detail` on a 403 (a gate refusal with an
  unusual reason) still reads as "unauthorized".
- Commands: `integrations_status`, `calendar_accounts`, `calendar_list`, `set_calendar_enabled`,
  `sync_calendar_account`, `remove_calendar_account`, `create_demo_account`, `api_base_url`. Ids are checked before any
  request; labels are trimmed, printable and at most 80 characters.

Verified here: vitest (screen, store, guards, demo answers), `cargo test` (allowlist and input checks), and a demo-mode
screenshot in a real browser. Not verified here: the Tauri window against a live API on Windows.

## Approvals sign-in fix and honesty pass (2026-11-10)

Found by reading the code (not by running the desktop against a live API):

- The API's `/approvals` and `/approvals/{id}/...` routes were bearer-only, while the desktop signs in once with the
  bearer and afterwards sends only the session cookie plus the CSRF header. The server side was fixed separately
  (same guard as `/runs`); this pass covers the desktop only.
- `poll_approvals` swallowed every error, so a 401 or an outage looked like "no approvals".
- The approval dialog's "skip prompts for this kind" switch wrote `trustedKinds`, which nothing ever read. Approvals
  are always graded critical, so it was also always disabled for real requests.
- The autonomy selector only changes a UI store value; the API never sees it.

Changed:

- `src-tauri/src/poll.rs`: new `pending_result` maps the poll result to the pending list or a reason code
  (`unauthorized`, `unreachable`, `http_<n>`, `bad_response`; never a body). `poll_approvals` emits the new
  `approval://state` event (`{reason: string | null}`) when that changes, and still emits `approval://pending`
  only on success. `src-tauri/src/model.rs`: `ApprovalsStateEvent`.
- `src/lib/guards.ts`, `ipc.ts`, `events.ts`, `store/useApprovalStore.ts`: the event is validated, bound, and stored
  as `unavailable`. `src/layouts/TopBar.tsx` shows "Approvals unavailable (<reason>)" beside the pending button,
  using `reasonText` (`src/lib/reasons.ts` gained the three transport codes).
- Trust/bypass: removed rather than relabelled (smaller). `trust`, `trustedKinds`, `canBypass` and the switch in
  `src/components/hitl/ApprovalModal.tsx` are gone. The `@radix-ui/react-switch` dependency, which only the switch used,
  was removed too.
- Autonomy: kept, labelled "Autonomy level (UI only, not enforced)" with a tooltip saying every action still needs
  approval. No backend behaviour was invented.
- `src-tauri/src/api.rs`: `decide` now builds its request in `decide_request` so it can be tested.

Tests added: Rust `approvals_failure_is_a_reason_code_not_an_empty_list` (poll.rs) and
`decisions_carry_csrf_and_never_the_bearer` (api.rs); TS "approvals unavailable" block in `src/lib/polish.test.tsx`
(indicator shows, updates and clears; guard rejects non-reason payloads; autonomy label). Removed the two
`canBypass` tests and replaced the switch assertion in `desktop.test.tsx` with "no switch".

Not done:

- Real autonomy enforcement is deferred; it needs a backend setting and policy tests first.
- The decide test checks the built request (method, CSRF header, no `Authorization`, path). The cookie jar is
  applied by reqwest at send time, so it is not visible without a mock server; that was not added.
- The desktop only calls approve and deny; it has no "execute" call. Whether execute is needed was not examined.
- Nothing was verified against a live API or in the running desktop window; no e2e was run.

Live check 2026-12-22 (owner-reported, `phase-1-smoke-test.md` Check B steps 1 to 4): approving and
executing a note order from the desktop passed, and a denied order ended denied. This supersedes the
last bullet above for approve, execute and deny. Step 5 (outage banners for a stopped worker and a stopped API) passed the same day.

## Local model

The left pane's **Local model** card lists the models found on this computer: Ollama, LM Studio, llama.cpp
server and Jan, each on its fixed `127.0.0.1` port. Nothing is scanned beyond those four. **Automatic** (the
default) uses the first Ollama model, as before. Picking another model sends run summaries to that server; the
pick is kept in the same per-user folder as the calendar tokens, never in the repo, and is ignored if the model
is no longer installed. Only Ollama is ever used without a pick, so a stray process on a common port (8080)
never receives project facts. Your pick beats `OLLAMA_MODEL` in `.env`; **Automatic** goes back to it.

## Calendar view

The **Calendar** button on the left rail (the **Integrations** button is the puzzle-block one below it) opens a
main view over the centre of the window: a Monday-first month grid with a day panel, and a **Year** view that
shows all twelve months at a glance (click one to open it). It reads each connected account's month through
`GET /calendar/months/{month}?connection_id=…` (the `calendar_month` command), one request per account, so one
account failing never hides another's events; a failure shows as a reason code. The API fetches a stale month
itself through its gate; the Year view asks for its months one after another, not all at once. Event text is
from outside, so it is only ever shown as text (no markup, no links), and nothing here edits a calendar or signs in.

## Work orders view

The **Work orders** button on the left rail opens a main view over the centre (it replaces the Calendar view if that
is open; press the button again to close it). A badge on the button counts orders that need action (awaiting
approval, needs reconciliation, ready, running, verifying). The left list shows each order's status spelled out,
its title, a reason and its age, with a **stale** mark on an in-flight order that has not moved for two minutes,
and a filter (All, Needs action, Finished). The right pane shows the approval, the receipt, the verification and the
history. Design: `docs/design/desktop-workorders.md`.

It is a thin client of `GET /workorders`, `GET /workorders/{id}` and `POST /workorders/{id}/execute|cancel|reconcile`
(the `work_orders`, `work_order` and `work_order_action` commands). The Rust side checks the id and allows only those
three actions before any request, and passes error codes through `DETAIL_CODES` only. **Execute** is hold-to-activate
and appears only once the order's approval is approved; **Cancel** takes a second confirming click; **Reconcile**
reads the effect back and never resends. A refused action shows its reason and reloads where the order stands. The
list refreshes every 5 seconds while the view is open and the window is visible (the badge every 15 seconds). A
`fake` adapter is always labelled as a demo. Approving still happens in the Approvals dialog ("Open approvals"),
and submitting a signal stays in the web app. Titles and reasons are shown as text, never markup.

## Coding Agents terminal

In the desktop app, open **Coding Agents** beside Terminal and Runs. Select Claude Code, Codex, or Gemini and
click **Start** with an approved project selected. Gemini uses Google's Antigravity CLI (`agy`). Install the
chosen CLI on PATH first. **Perplexity — web research** opens the official site in your browser. **Stop** ends
the terminal session. Switching tabs or reloading the window keeps the session open: the native side keeps the
last 256 KiB of output and a reloaded page re-attaches to it (`attach_coding_agent`). Closing the window ends the
session. The clients use their own sign-in,
permissions and usage limits. The desktop launch excludes inherited provider API keys for Anthropic, OpenAI, Google, and Perplexity.

The client list marks which of the three fixed clients are on `PATH` ("(not installed)" and disabled). The check only looks
for the file; it never runs a program, and no other client can be added without a code change.

## One-click start

Double-click `Start SIVART.bat` (or run `.\scripts\start-sivart.ps1`). It starts Docker and the database if they are
not running, then the API and the worker if they are not already up, then the desktop app. Closing the app window
stops the API and worker it started (ones that were already running are left alone). Logs are in
`%LOCALAPPDATA%\SIVART\logs`.
