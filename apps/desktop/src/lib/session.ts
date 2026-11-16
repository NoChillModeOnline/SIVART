import { useConnectionStore } from "../store/useConnectionStore";
import { ipc, isTauri } from "./ipc";
import { refreshProject } from "./project";

/**
 * Sign in with the owner token the Rust side reads from the repo's .env. The token never passes
 * through this code. Returns null on success, else a short reason code.
 */
export async function signInFromEnv(): Promise<string | null> {
  const conn = useConnectionStore.getState();
  conn.setStatus("connecting");
  try {
    await ipc.connectFromEnv();
  } catch (err) {
    const code = typeof err === "string" ? err : "unknown";
    conn.setStatus("disconnected", code);
    return code;
  }
  conn.setStatus("connected");
  conn.setDialogOpen(false);
  void refreshProject(); // learn the API's folders and move to one
  return null;
}

/** At launch: if .env has a token, sign in with it; otherwise (or on failure) ask for one. */
export async function autoConnect(): Promise<void> {
  if (!isTauri()) return;
  const conn = useConnectionStore.getState();
  try {
    const env = await ipc.envStatus();
    conn.setEnv(env.has_token, env.path, env.api_base, env.api_source);
    if (env.has_token && (await signInFromEnv()) === null) return;
  } catch {
    // fall through to the dialog
  }
  useConnectionStore.getState().setDialogOpen(true);
}
