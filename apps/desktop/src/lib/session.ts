import { useConnectionStore } from "../store/useConnectionStore";
import { ipc, isTauri } from "./ipc";
import { refreshProject } from "./project";

const RETRY_MS = 5000;

/** "stopped": a halt or another sign-in took over, so the caller has nothing left to do. */
const STOPPED = "stopped";

/** One attempt with the .env token. Null on success. A halt that lands during the attempt wins. */
async function attempt(): Promise<string | null> {
  try {
    await ipc.connectFromEnv();
  } catch (err) {
    return typeof err === "string" ? err : "unknown";
  }
  if (useConnectionStore.getState().status === "disconnected") {
    await ipc.disconnect().catch(() => undefined);
    return STOPPED;
  }
  return null;
}

function connected(): null {
  const conn = useConnectionStore.getState();
  conn.setStatus("connected");
  conn.setDialogOpen(false);
  void refreshProject(); // learn the API's folders and move to one
  return null;
}

/**
 * Sign in with the owner token the Rust side reads from the repo's .env. The token never passes
 * through this code. Returns null on success, else a short reason code.
 */
export async function signInFromEnv(): Promise<string | null> {
  useConnectionStore.getState().setStatus("connecting");
  const code = await attempt();
  if (code === null) return connected();
  const conn = useConnectionStore.getState();
  if (conn.status !== "connecting") return STOPPED;
  conn.setStatus("disconnected", code);
  return code;
}

async function retryWhileUnreachable(): Promise<string | null> {
  let code = await signInFromEnv();
  if (code !== "unreachable") return code;
  const conn = useConnectionStore.getState();
  conn.setStatus("reconnecting", code);
  conn.setDialogOpen(false);
  // Only "unreachable" is retried: a rejected token is never sent twice (login lockout).
  while (code === "unreachable") {
    await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    if (useConnectionStore.getState().status !== "reconnecting") return STOPPED;
    code = await attempt();
    if (code === null) return connected();
    if (useConnectionStore.getState().status !== "reconnecting") return STOPPED;
  }
  useConnectionStore.getState().setStatus("disconnected", code);
  return code;
}

let pending: Promise<string | null> | null = null;

/** `signInFromEnv`, repeated while the API is not answering. Callers share one loop. */
export function signInWithRetry(): Promise<string | null> {
  pending ??= retryWhileUnreachable().finally(() => {
    pending = null;
  });
  return pending;
}

/** At launch: if .env has a token, sign in with it; otherwise (or on failure) ask for one. */
export async function autoConnect(): Promise<void> {
  if (!isTauri()) return;
  const conn = useConnectionStore.getState();
  try {
    const env = await ipc.envStatus();
    conn.setEnv(env.has_token, env.path, env.api_base, env.api_source);
    if (env.has_token) {
      const code = await signInWithRetry();
      if (code === null || code === STOPPED) return;
    }
  } catch {
    // fall through to the dialog
  }
  useConnectionStore.getState().setDialogOpen(true);
}
