/** Plain-language text for a run's reason code. Unknown codes are shown as-is (they are codes, not messages). */
const REASONS: Record<string, string> = {
  path_denied: "the folder is outside the API's REPO_ROOTS",
  not_a_git_repo: "that folder is not a git repository",
  git_unavailable: "git could not be started on this machine",
  git_timeout: "git took too long to answer",
  unsafe_repo_config: "the repository's git config can run programs, so it was not read",
  gitdir_outside_roots: "the repository's git data lives outside the approved folders",
  internal_error: "something unexpected went wrong; details are in the server log",
  manifest_changed: "the skill changed after this run was queued; start a new run",
  worker_restarted: "the worker restarted while this run was in progress",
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
  unknown_connection: "this account is no longer connected",
  unknown_calendar: "this calendar no longer exists",
  store_unavailable: "the calendar store is not available",
  outlook_not_configured: "Outlook sign-in is not set up",
  google_not_configured: "Google sign-in is not set up",
  invalid_month: "that month is not allowed",
  demo_disabled: "sample accounts are switched off",
  sign_out_failed: "disconnecting failed and nothing was changed",
  worker_unknown: "the API could not tell",
};

export function reasonText(code: string | null): string {
  if (code === null) return "unknown reason";
  const hint = REASONS[code];
  return hint === undefined ? code : `${code}: ${hint}`;
}
