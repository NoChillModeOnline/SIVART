/** Plain-language text for a run's reason code. Unknown codes are shown as-is (they are codes, not messages). */
const REASONS: Record<string, string> = {
  path_denied: "the folder is outside the API's REPO_ROOTS",
  invalid_input: "the skill rejected its input",
  spawn_denied: "the skill tried to start a sub-agent it may not start",
  child_failed: "a sub-agent it started did not finish",
  timeout: "the run took too long",
  cancelled: "cancelled",
  unauthorized: "the session is not accepted",
  unreachable: "the API is not answering",
  bad_response: "the API sent something unexpected",
  not_found: "the API does not know that",
  rate_limited: "too many requests, try again in a minute",
  store_unavailable: "the calendar store is not available",
  unknown_account: "that account no longer exists",
  unknown_calendar: "that calendar no longer exists",
  outlook_not_configured: "Outlook sign-in is not set up",
  sign_in_unavailable: "sign-in is not available",
  sign_in_start_failed: "sign-in could not start",
  sign_out_failed: "the sign-in could not be removed, nothing was changed",
  sync_in_progress: "a sync for this account is already running",
  sync_inconclusive: "the sync could not be confirmed, try again",
  account_not_syncable: "this account cannot be synced right now",
  provider_unavailable: "the calendar service is not available",
  idempotency_key_conflict: "that sync request was already used for another account",
  demo_accounts_disabled: "demo accounts are switched off",
  invalid_window: "that date range is not allowed",
};

export function reasonText(code: string | null): string {
  if (code === null) return "unknown reason";
  const hint = REASONS[code];
  return hint === undefined ? code : `${code}: ${hint}`;
}
