# Plan: Obsidian note as the first real work-order adapter

Status: draft, 2026-12-20. Implements ADR 0009 (proposed, PR #85). Nothing here is built. The ADR's three owner
questions are answered below with **assumed defaults**; change them before slice 1 if you disagree.

Goal: `add note: <title> | <body>` becomes a work order that, after approval, writes one note into the owner's
vault, and completes only after a separate read-back confirms the file. The whole path (gate, executor, receipt,
verifier, reconcile, sweeper) is reused; only the type, planner rule, verifier and labelling are new.

Rules for every slice: failing test first (CLAUDE.md), one commit per slice, and the four gates before it is called
done: `make lint && make typecheck && make test && make secrets`. Desktop and web changes also run their own
typecheck, tests and build. Slice reports say which gates actually ran.

## Assumed answers to the ADR questions

| Question | Assumption | Why |
|---|---|---|
| First adapter | Obsidian note (`obsidian.write`, mode `create`) | Local, no credentials, reversible by the owner, readable back |
| Where it may write | Fixed folder `Inbox/` in the vault, code-chosen | The signal text can never pick a path |
| Note already exists | Refuse (never overwrite) | The handler already refuses a different note and replays an identical one |

## What already exists (reused, not changed)

- `obsidian.write` (`packages/tools/obsidian.py`): `EXTERNAL_EFFECT`, already in the gate registry and handlers when
  `OBSIDIAN_VAULT` is set (`apps/api/toolset.py`). `create` links the note in whole or not at all, raises
  `ObsidianConflictError` for a different note, and returns `created: false` for an identical one.
- The approval fingerprint binds the tool and arguments, so a changed path or content is refused after approval.
- Gate, executor, receipt, `reconcile`, and the sweeper (PR #84) need no change.

## What the code needs

| Need | Where | Note |
|---|---|---|
| New type `create_note` | `WorkOrderType`, `WorkOrder` validator (`packages/orchestrator/models.py`) | Params `title`, `body`, `path`, `content_sha256`, all strings (`params` is `dict[str, str]`) |
| Migration 0016 | `migrations/versions/0016_*.py`, `packages/orchestrator/db.py` | Widens `ck_work_orders_type` to `('create_task','create_note')`; no table, trigger or grant change |
| Planner rule | `packages/orchestrator/planner.py` | Prefix `add note:`; path and content computed in code |
| Verifier `create_note` | `packages/verification/create_note.py`, registered in `apps/api/main.py` | Reads the file through its own `NoteReader`, never the handler's result |
| Per-tool adapter label | `OrchestratorService._receipt` (`service.py:358`) | Today one service-wide `adapter_name="fake"`; must become tool to adapter (`fake.tasks.create` to `fake`, `obsidian.write` to `obsidian`) |
| Honest labelling in the GUIs | web `Workflows.tsx` (`DemoNotice` is unconditional at line 210, "Completed and verified (demo adapter)" at 140), web `types.ts` (`type` is `"create_task" \| null`) | Show the demo notice only when the adapter is `fake`. The desktop view already does |
| Vault off | planner/service | No vault configured: an `add note:` signal becomes `blocked` with reason `vault_not_configured`; never reaches the gate |

## Design details

**Planner.** Text after `add note:` is split on the first ` | ` into title and body. The body is optional, one line
(signals are whitespace-collapsed by `normalize_text`), at most 1500 characters; the title at most 200 (the existing
`MAX_TITLE_LENGTH`). Empty title, too-long title or body give `empty_title`, `title_too_long`, `body_too_long`.
Code, never text, builds:

- `path` = `Inbox/<UTC date>-<slug of title>-<first 8 hex of the work order id>.md`. The slug is lowercase ASCII
  letters, digits and hyphens, at most 40 characters, `note` if nothing survives. The id suffix makes a collision
  with an existing note practically impossible, so a conflict means something else wrote there.
- `content` = `# <title>\n\n<body>\n` (or `# <title>\n` with no body), then `content_sha256` of it.
- One step: tool `obsidian.write`, arguments `{path, content, mode: "create"}`, key from `derive_key`, verifier
  `create_note`. The work order stores `title`, `body`, `path`, `content_sha256`.

**Verifier.** `NoteReader.read_back(path) -> str | None` opens `<vault>/<path>` through `resolve_within` against the
vault only (not the handler's `_create`), reads UTF-8, returns `None` if missing. The verifier compares the SHA-256
of what it read with `expected["content_sha256"]`: match is `passed` (`verified`), absent is `failed`
(`note_missing`), different is `failed` (`note_mismatch`), a read error is `inconclusive` (exception type only).
Evidence holds booleans only, never note text or path.

**Failure modes (all by existing machinery).**

- Handler raises after writing, or the process dies after writing: `needs_reconciliation`, then read-back finds the
  file and completes it with a `reconciled` receipt. Nothing is sent twice.
- `Inbox/` does not exist: the handler raises `PathDeniedError` (it never creates folders), the order goes to
  `needs_reconciliation`, read-back says `note_missing`, and it ends `failed`. **Decision for the owner** below.
- A different note is already at the path: `ObsidianConflictError`, then `needs_reconciliation`, then `failed`
  (`note_mismatch`). The owner's note is untouched.

## Slices, in build order

| # | Slice | First failing test | Files |
|---|---|---|---|
| 1 | Per-tool adapter label | A receipt for `fake.tasks.create` says `fake`; for a tool with no mapping the label falls back to the tool name | `packages/orchestrator/service.py`, `tests/unit/test_orchestrator.py` |
| 2 | Type, model validation and migration 0016 | `create_note` order with a missing or oversized param is rejected; `test_models_match_migrations` passes; `sivart_app` privileges unchanged (`test_db_privileges.py` still passes) | `models.py`, `db.py`, `migrations/versions/0016_*.py`, `tests/unit/test_orchestrator.py`, `tests/integration/test_work_orders_postgres.py` |
| 3 | Planner rule and path builder | Table of signals: valid, no body, `|` in the body, empty/too-long title, unicode and path-like titles (`../x`, `a/b`, `.hidden`) all give a path inside `Inbox/` or a reason code; the text can never change tool, path folder or mode | `planner.py`, `tests/unit/test_planner_note.py` |
| 4 | `NoteReader` and `create_note` verifier | Passed, missing, mismatch, unreadable; a symlink or junction at the path is not followed; the verifier never calls the handler | `packages/verification/create_note.py`, `tests/unit/test_create_note_verifier.py` |
| 5 | Wire-up and vault-off refusal | Without a vault `add note:` is `blocked` (`vault_not_configured`) and no approval is created; with a vault the order parks for approval; a hostile note body asserts no extra tool call, no approval change | `apps/api/main.py`, `service.py`, `tests/unit/test_workorders_api.py` |
| 6 | End to end with a real temp vault | Submit, approve, execute: file exists in `Inbox/`, order `completed`, receipt `adapter: obsidian`; kill between write and receipt then reconcile completes with exactly one file; a pre-existing different note ends `failed` and is untouched; replaying execute writes nothing | `tests/integration/test_work_orders_note.py` (tmp_path vault; SQL variants run where Postgres exists) |
| 7 | GUI labelling and types | Web: no demo notice for an `obsidian` receipt, notice kept for `fake`; `create_note` renders; desktop shows no demo line for `obsidian` | `apps/web/src/lib/types.ts`, `pages/Workflows.tsx` + test, desktop `WorkOrdersView.test.tsx` |
| 8 | Docs | Paths and symbols exist (grep) | `docs/adr/0009-*` (status accepted once you agree), `docs/sivart-os.md`, `docs/implementation-status.md`, `docs/recovery-runbook.md`, `docs/threat-model.md` (note text is untrusted; path is code-chosen) |

Slices 1 to 6 need no network and no real vault (a temp folder). Slice 6's live variant, a real vault and a real
approval click in the GUI, is the owner's opt-in smoke test and is not run in CI.

## Acceptance (from CLAUDE.md rules)

- Model output stays a proposal; the planner is code and only a closed type, never text, picks tool, path and risk.
- No new tool and no new privilege; the gate and executor are not bypassed.
- Every denial path has a test: vault off, bad title, path-like title, conflict, missing folder, mismatch, replay.
- No note text, path or exception message in a log, audit row, response or evidence (reason codes only).
- The fake adapter stays labelled `fake`; the real one is labelled `obsidian`.

## Decisions for the owner

1. **Missing `Inbox/` folder.** Recommended: the owner creates it once, and the setup docs say so. Alternative: API
   startup creates `<vault>/Inbox` when a vault is configured (one `mkdir` by app code, outside the gate).
2. **Body separator.** Recommended: ` | `. It keeps the signal grammar one line. Alternative: title only, no body.
3. **Plain-text body.** Notes are Markdown, but the body is inserted as given after a title heading, so a body like
   `[[link]]` or `#tag` will take effect inside Obsidian. Recommended: accept that, since the owner writes the
   signal. Alternative: escape Markdown, which makes real notes awkward.
4. **Run order against PR #84 and #88.** The sweeper (#84) should merge first so a stranded note order is settled
   automatically; the desktop view (#88) works with either type.

## Known limits to state in the report

One step and one note per order, no multi-line body, no append mode, no editing or deleting a note, and the folder is
fixed. Reading the note back proves the file exists with that content, not that Obsidian has indexed it.
