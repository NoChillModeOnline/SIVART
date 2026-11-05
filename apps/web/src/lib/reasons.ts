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
  timeout: "The run took longer than the skill allows.",
  internal_error: "Something unexpected went wrong. Details are in the server log.",
  unreachable: "The SIVART API is not reachable.",
  unknown_skill: "That skill does not exist.",
  unknown_run: "That run does not exist.",
};

export function reasonText(code: string | null | undefined): string {
  if (!code) return "";
  return REASONS[code] ?? code;
}

const ROUTING: Record<string, string> = {
  ollama_available: "Local model (Ollama)",
  ollama_unavailable: "No model: Ollama is configured but not reachable",
  no_model_configured: "No model configured",
};

export function routingText(reason: string | null | undefined): string {
  if (!reason) return "";
  return ROUTING[reason] ?? reason;
}
