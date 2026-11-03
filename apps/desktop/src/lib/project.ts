import { useAgentStore } from "../store/useAgentStore";
import { useProjectStore } from "../store/useProjectStore";
import { ipc } from "./ipc";

/** Normalise for comparison only: forward slashes, no trailing slash, case-folded on Windows paths. */
function norm(path: string): string {
  const slashed = path.replaceAll("\\", "/").replace(/\/+$/, "");
  return /^[a-zA-Z]:/.test(slashed) ? slashed.toLowerCase() : slashed;
}

/** True when `path` is `root` or sits under it. Pure string logic; the real check is the server's. */
export function isInside(path: string, root: string): boolean {
  if (path === "" || root === "") return false;
  const p = norm(path);
  const r = norm(root);
  return p === r || p.startsWith(`${r}/`);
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
): Check[] {
  const checks: Check[] = [];
  if (project === "") {
    return [{ ok: false, text: "No project chosen." }];
  }
  if (apiRoots === null) {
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
  } catch {
    return; // stays unknown; the checks keep saying so
  }
  useProjectStore.getState().setApiRoots(roots);
  const agent = useAgentStore.getState();
  const first = roots[0];
  if (first !== undefined && !roots.some((r) => isInside(agent.projectPath, r))) {
    agent.setProjectPath(first);
  }
}
