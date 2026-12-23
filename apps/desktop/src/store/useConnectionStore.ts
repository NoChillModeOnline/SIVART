import { create } from "zustand";

/** "reconnecting": the API is not answering (starting or restarting?). It keeps retrying by itself. */
export type ConnectionStatus = "disconnected" | "connecting" | "connected" | "reconnecting";

interface ConnectionState {
  status: ConnectionStatus;
  /** Short reason code from the backend for the last failed attempt; never a response body. */
  error: string | null;
  setStatus: (status: ConnectionStatus, error?: string | null) => void;
  /** Emergency halts so far; a sign-in that sees this change must not keep its session. */
  halts: number;
  halt: () => void;
  /** Whether the connect dialog is showing; shared so the top bar and icon rail can both open it. */
  dialogOpen: boolean;
  setDialogOpen: (open: boolean) => void;
  /** Whether the repo's .env offers a token (the token itself is never held here) and where from. */
  envHasToken: boolean;
  envPath: string | null;
  /** The API address the app will use (null: it refused the configured one) and where it came from. */
  apiBase: string | null;
  apiSource: string;
  setEnv: (hasToken: boolean, path: string | null, apiBase?: string | null, apiSource?: string) => void;
}

export const useConnectionStore = create<ConnectionState>((set) => ({
  status: "disconnected",
  error: null,
  setStatus: (status, error = null) => set({ status, error }),
  halts: 0,
  halt: () => set((s) => ({ status: "disconnected", error: null, halts: s.halts + 1 })),
  dialogOpen: typeof window !== "undefined" && "__TAURI_INTERNALS__" in window,
  setDialogOpen: (dialogOpen) => set({ dialogOpen }),
  envHasToken: false,
  envPath: null,
  apiBase: null,
  apiSource: "default",
  setEnv: (envHasToken, envPath, apiBase = null, apiSource = "default") =>
    set({ envHasToken, envPath, apiBase, apiSource }),
}));

/** Where the API address came from, in words the owner can act on. */
export function apiSourceLabel(source: string): string {
  if (source === "environment") return "SIVART_API_URL in the environment";
  if (source === ".env") return "SIVART_API_URL in .env";
  return "default address";
}

const MESSAGES: Record<string, string> = {
  unauthorized: "Token rejected.",
  session_expired: "Your session ended (the API restarted or signed you out). Paste the token to sign in again.",
  unreachable: "SIVART API is not reachable.",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  base_not_loopback_http: "SIVART_API_URL must be plain http on this machine.",
  not_connected: "Not connected.",
  env_not_found: "No .env found beside the project's pyproject.toml.",
  token_missing: "OWNER_API_TOKEN is not set in .env.",
  env_unreadable: "Could not read .env.",
  env_too_large: "The .env file is unexpectedly large.",
};

/** `target` names the address the app tried, so a wrong port is visible instead of assumed. */
export function connectMessage(code: string, target?: { base: string | null; source: string }): string {
  if (code === "unreachable" && target?.base) {
    return `SIVART API is not reachable at ${target.base} (${apiSourceLabel(target.source)}). Is it running on that port?`;
  }
  return MESSAGES[code] ?? "Could not connect.";
}
