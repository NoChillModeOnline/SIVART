import { useConnectionStore } from "../store/useConnectionStore";
import { useToastStore } from "../store/useToastStore";
import { ipc, isTauri } from "./ipc";
import { refreshProject } from "./project";

const RETRY_MS = 5000;

/** "stopped": a halt or another sign-in took over, so the caller has nothing left to do. */
const STOPPED = "stopped";

/** A sign-in is stale once a newer one starts or the owner halts. */
interface Claim {
  id: number;
  halts: number;
}

let latest = 0;
let queue: Promise<unknown> = Promise.resolve();
let pending: Promise<string | null> | null = null;

function claim(): Claim {
  pending = null; // any earlier retry loop is now stale
  return { id: ++latest, halts: useConnectionStore.getState().halts };
}

const halted = (c: Claim) => useConnectionStore.getState().halts !== c.halts;
const stale = (c: Claim) => c.id !== latest || halted(c);

/** One attempt. Null on success. Attempts run one at a time, so an older one never replaces a newer session. */
function attempt(mine: Claim, connect: () => Promise<void>): Promise<string | null> {
  const run = queue.then(async () => {
    if (stale(mine)) return STOPPED;
    try {
      await connect();
    } catch (err) {
      return typeof err === "string" ? err : "unknown";
    }
    if (halted(mine)) {
      // The halt went out before this session existed, so send it again on the new one.
      await ipc.emergencyHalt().catch(() =>
        useToastStore.getState().push({ tone: "fail", text: "Emergency Halt did not reach the API. Sign in and halt again." }),
      );
      return STOPPED;
    }
    if (stale(mine)) {
      await ipc.disconnect().catch(() => undefined);
      return STOPPED;
    }
    return null;
  });
  queue = run.catch(() => undefined);
  return run;
}

function connected(): null {
  const conn = useConnectionStore.getState();
  conn.setStatus("connected");
  conn.setDialogOpen(false);
  void refreshProject(); // learn the API's folders and move to one
  return null;
}

async function signIn(mine: Claim, connect: () => Promise<void>): Promise<string | null> {
  useConnectionStore.getState().setStatus("connecting");
  const code = await attempt(mine, connect);
  if (stale(mine)) return STOPPED;
  if (code === null) return connected();
  useConnectionStore.getState().setStatus("disconnected", code);
  return code;
}

/**
 * Sign in with the owner token the Rust side reads from the repo's .env. The token never passes
 * through this code. Returns null on success, else a short reason code.
 */
export function signInFromEnv(): Promise<string | null> {
  return signIn(claim(), () => ipc.connectFromEnv());
}

/** Sign in with a pasted token; it is passed straight on and never kept. */
export function connectByHand(token: string): Promise<string | null> {
  return signIn(claim(), () => ipc.connect(token));
}

async function retryWhileUnreachable(): Promise<string | null> {
  const mine = claim();
  let code = await signIn(mine, () => ipc.connectFromEnv());
  if (code !== "unreachable") return code;
  const conn = useConnectionStore.getState();
  conn.setStatus("reconnecting", code);
  conn.setDialogOpen(false);
  const takenOver = () => stale(mine) || useConnectionStore.getState().status !== "reconnecting";
  // Only "unreachable" is retried: a rejected token is never sent twice (login lockout).
  while (code === "unreachable") {
    await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    if (takenOver()) return STOPPED;
    code = await attempt(mine, () => ipc.connectFromEnv());
    if (takenOver()) return STOPPED;
    if (code === null) return connected();
  }
  useConnectionStore.getState().setStatus("disconnected", code);
  return code;
}

/** `signInFromEnv`, repeated while the API is not answering. Callers share one loop. */
export function signInWithRetry(): Promise<string | null> {
  if (pending !== null) return pending;
  const run = retryWhileUnreachable().finally(() => {
    if (pending === run) pending = null;
  });
  pending = run;
  return run;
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
