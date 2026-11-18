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
  rate_limited: "too many requests; it retries by itself",
  server_error: "the API reported an error",
  model_not_used: "this skill runs without a model",
  sync_in_progress: "a sync for this account is already running",
  unknown_account: "this account no longer exists",
  provider_unavailable: "the calendar provider is not available",
  sync_inconclusive: "the sync could not be confirmed",
  idempotency_key_conflict: "this request key was already used",
  sign_out_failed: "sign-out failed and nothing was changed",
  worker_unknown: "the API could not tell",
};

export function reasonText(code: string | null): string {
  if (code === null) return "unknown reason";
  const hint = REASONS[code];
  return hint === undefined ? code : `${code}: ${hint}`;
}
