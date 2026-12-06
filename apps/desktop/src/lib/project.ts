import { useAgentStore } from "../store/useAgentStore";
import { useProjectStore } from "../store/useProjectStore";
import { ipc } from "./ipc";

/**
 * A path as a person should read it: the Windows verbatim prefix is dropped (`\\?\D:\x` becomes
 * `D:\x`, `\\?\UNC\srv\share` becomes `\\srv\share`). For display only; send the original to the API.
 */
export function displayPath(path: string): string {
  return path.replace(/^\\\\\?\\UNC\\/i, "\\\\").replace(/^\\\\\?\\/, "");
}

/**
 * Normalise for comparison only: forward slashes, no trailing slash, case-folded on Windows paths.
 * The Rust side canonicalizes roots, which on Windows yields `\\?\F:\x` or `\\?\UNC\srv\share`;
 * those are rewritten to the plain `F:\x` and `\\srv\share` the folder picker gives.
 */
function norm(path: string): string {
  const plain = displayPath(path);
  const slashed = plain.replaceAll("\\", "/").replace(/\/+$/, "");
  return /^[a-zA-Z]:/.test(slashed) ? slashed.toLowerCase() : slashed;
}

/** True when `path` is `root` or sits under it. Pure string logic; the real check is the server's. */
export function isInside(path: string, root: string): boolean {
  if (path === "" || root === "") return false;
  const p = norm(path);
  const r = norm(root);
  return p === r || p.startsWith(`${r}/`);
}

/** Why the API's folder list could not be read. 404 means an API older than this app. */
export function apiErrorText(code: string): string {
  if (code === "not_found") {
    return "This API has no folder list (it is older than this app). Restart it from the current branch, or type a folder below.";
  }
  if (code === "unauthorized") return "Not signed in to the API. Use Connect.";
  return "Could not ask the API for its folders. Type a folder below.";
}

export interface Check {
  ok: boolean;
  text: string;
}

/**
 * What stands between the chosen project and a working run. `apiRoots` is null until the API has
 * answered; the desktop's own roots gate the context pane, the API's gate the skills.
 */
export function projectChecks(
  project: string,
  apiRoots: string[] | null,
  desktopRoots: string[],
  apiError: string | null = null,
): Check[] {
  const checks: Check[] = [];
  if (project === "") {
    return [{ ok: false, text: "No project chosen." }];
  }
  if (apiRoots === null && apiError !== null) {
    checks.push({ ok: false, text: apiErrorText(apiError) });
  } else if (apiRoots === null) {
    checks.push({ ok: false, text: "Connect to check the API's allowed folders." });
  } else if (apiRoots.length === 0) {
    checks.push({ ok: false, text: "The API allows no folders. Set REPO_ROOTS in .env and restart the API and worker." });
  } else if (apiRoots.some((r) => isInside(project, r))) {
    checks.push({ ok: true, text: "Runs allowed here (inside the API's REPO_ROOTS)." });
  } else {
    checks.push({ ok: false, text: "Runs will be denied: this folder is outside the API's REPO_ROOTS." });
  }
  if (desktopRoots.length === 0) {
    checks.push({ ok: false, text: "Set SIVART_APPROVED_ROOTS and restart the app to read context files." });
  } else if (desktopRoots.some((r) => isInside(project, r))) {
    checks.push({ ok: true, text: "Context files readable (inside SIVART_APPROVED_ROOTS)." });
  } else {
    checks.push({ ok: false, text: "Context files unreadable: outside SIVART_APPROVED_ROOTS." });
  }
  return checks;
}

/**
 * After connecting: learn the API's folders and, if the current project is not inside one, move to
 * the first. The API is the source of truth, so this removes the REPO_ROOTS mismatch at the root.
 */
export async function refreshProject(): Promise<void> {
  let roots: string[];
  try {
    roots = await ipc.apiRoots();
  } catch (err) {
    useProjectStore.getState().setApiRootsError(typeof err === "string" ? err : "unknown");
    return; // roots stay unknown; the pane says why and lets you type a folder
  }
  useProjectStore.getState().setApiRoots(roots);
  const agent = useAgentStore.getState();
  const first = roots[0];
  if (first !== undefined && !roots.some((r) => isInside(agent.projectPath, r))) {
    agent.setProjectPath(first);
  }
}
