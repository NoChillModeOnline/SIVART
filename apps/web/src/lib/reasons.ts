// Server reason codes -> text a person can act on. Unknown codes fall back to the code itself.

const REASONS: Record<string, string> = {
  path_denied:
    "That folder is not inside an approved root. Add it to REPO_ROOTS and restart the worker.",
  unsafe_repo_config:
    "This repository's git config can run programs (a filter, diff tool or credential helper), so SIVART refused to read it.",
  gitdir_outside_roots:
    "This folder's git data lives outside the approved roots (a linked worktree or a redirected .git). Approve the folder that holds the real repository.",
  not_a_git_repo: "That folder is not a git repository.",
  git_unavailable: "git could not be started on this machine.",
  git_timeout: "git took too long to answer.",
  manifest_changed: "The skill was updated after this run was queued. Start a new run.",
  worker_restarted: "The worker restarted while this run was in progress.",
  invalid_input: "The input does not match what the skill expects.",
  spawn_denied: "The skill tried to start a sub-agent it is not allowed to start.",
  child_failed: "A sub-agent this run started did not finish. Open its run for the reason.",
  propose_denied: "The skill tried to propose a change it is not allowed to propose.",
  proposal_unavailable: "The skill could not propose its change; the run's result says why.",
  timeout: "The run took longer than the skill allows.",
  internal_error: "Something unexpected went wrong. Details are in the server log.",
  unreachable: "The SIVART API is not reachable.",
  unknown_skill: "That skill does not exist.",
  unknown_request: "That approval request does not exist.",
  not_pending: "Someone already decided this request, or it is no longer waiting. Nothing was changed.",
  expired: "This request expired before it was decided. Nothing ran; the tool must ask again.",
  not_owner: "Only the owner can decide approvals.",
  verified: "The effect was read back and matches what was requested.",
  approval_required: "Waiting for your approval. Nothing has run.",
  unsupported_request:
    'Nothing was done. SIVART only understands "add task: <title>" and "add note: <title> | <body>" so far.',
  vault_not_configured: "No Obsidian vault is set up, so a note cannot be written. Nothing was done.",
  body_too_long: "The note body is too long (1500 characters at most). Nothing was created.",
  note_missing: "The note was not found in the vault, so nothing was written.",
  note_mismatch: "A different note is already at that path. It was left untouched.",
  empty_signal: "Type something first.",
  signal_too_long: "That text is too long (2000 characters at most). Nothing was created.",
  error: "The request was refused (for example, the text is far too long). Nothing was created.",
  work_order_approval:
    "This approval belongs to a work order. Approve it here, then run Execute on the work order.",
  dedupe_conflict: "That duplicate-detection key was already used with different text. Nothing was created.",
  approval_consumed: "The approval was used, but the outcome is unknown. Reconcile to check.",
  returned_before_run: "The action returned before it ran. Check it, then reconcile.",
  dedupe_key_too_long: "The duplicate-detection key is too long.",
  unknown_work_order: "That work order does not exist.",
  not_awaiting_approval: "This work order is not waiting for approval, so it cannot be executed now.",
  approval_pending: "Approve the request first; nothing has been approved yet.",
  approval_spent: "This approval was already used. Nothing ran again.",
  unknown_approval: "The approval for this work order cannot be found.",
  conflict: "Another change happened at the same moment. Reload and try again.",
  not_cancellable: "This work order has already finished or is running, so it cannot be cancelled.",
  not_reconcilable: "Only a work order that needs reconciliation (or is stuck running) can be reconciled.",
  too_recent:
    "Too recent to reconcile: the step may still be running. Reconcile is allowed 10 minutes after the last change.",
  approval_denied: "The approval was denied. Nothing ran.",
  approval_expired: "The approval expired before it was used. Nothing ran.",
  cancelled_by_owner: "Cancelled by the owner before anything ran.",
  cancelled_after_effect: "Cancelled after the action had already run. The action was not undone.",
  effect_recorded: "The action ran and its receipt is recorded.",
  interrupted: "Interrupted while running; check it and reconcile.",
  reconciling: "Reconciling against the recorded receipt.",
  gate_error: "The policy gate refused or failed. Nothing ran.",
  unexpected_authorization: "The gate returned an unexpected result. Nothing ran.",
  empty_title: "The task title is empty.",
  title_too_long: "The task title is too long (200 characters at most).",
  unknown_verifier: "No verifier is registered for this step.",
  unknown_run: "That run does not exist.",
  store_unavailable: "The calendar store is not available. Nothing was changed.",
  unknown_connection: "That calendar account is no longer connected.",
  unknown_calendar: "That calendar no longer exists.",
  outlook_not_configured:
    "Outlook sign-in is not set up. Follow the setup steps, then restart SIVART.",
  google_not_configured:
    "Google sign-in is not set up. Follow the setup steps, then restart SIVART.",
  invalid_credentials:
    "That does not look right. Copy the whole value from the provider's page, with nothing else. Nothing was saved.",
  configured_in_env: "These are set in .env, so they cannot be changed here.",
  already_configured: "Sign-in is already set up. Remove the saved ones first to replace them.",
  accounts_connected: "Disconnect the accounts that use these first. Nothing was removed.",
  sign_in_settings_invalid:
    "OUTLOOK_AUTHORITY or OUTLOOK_REDIRECT_URI in .env is not valid, so sign-in cannot start. Fix it there first.",
  save_failed: "They could not be saved on this computer. Nothing was changed.",
  sign_in_unavailable: "Sign-in is not available right now (the return address could not be opened).",
  sign_in_start_failed: "Sign-in could not be started. Nothing was changed.",
  sign_out_failed: "The sign-in could not be removed, so the account was not disconnected. Try again.",
  reconnect_not_supported: "This account cannot be reconnected (it is not a signed-in account).",
  demo_disabled: "Sample accounts are switched off (DEMO_CALENDAR_ENABLED).",
  invalid_month: "That month is not allowed.",
  "rate limit exceeded":
    "Too many requests from this computer (other tabs or the desktop app share the limit). Wait a minute and try again.",
};

export function reasonText(code: string | null | undefined): string {
  if (!code) return "";
  return REASONS[code] ?? code;
}

const ROUTING: Record<string, string> = {
  ollama_available: "Local model (Ollama)",
  ollama_detected: "Local model (Ollama), found automatically",
  local_chosen: "Local model you picked in the desktop app",
  ollama_unavailable: "No model: Ollama is configured but not reachable",
  no_model_configured: "No model configured",
  model_not_used: "No model used (this skill is deterministic)",
};

export function routingText(reason: string | null | undefined): string {
  if (!reason) return "";
  return ROUTING[reason] ?? reason;
}
