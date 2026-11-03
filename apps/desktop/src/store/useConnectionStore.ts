import { create } from "zustand";

/** "reconnecting": signed in, but the API is not answering (restarting?). It keeps retrying by itself. */
export type ConnectionStatus = "disconnected" | "connecting" | "connected" | "reconnecting";

interface ConnectionState {
  status: ConnectionStatus;
  /** Short reason code from the backend for the last failed attempt; never a response body. */
  error: string | null;
  setStatus: (status: ConnectionStatus, error?: string | null) => void;
  /** Whether the connect dialog is showing; shared so the top bar and icon rail can both open it. */
  dialogOpen: boolean;
  setDialogOpen: (open: boolean) => void;
  /** Whether the repo's .env offers a token (the token itself is never held here) and where from. */
  envHasToken: boolean;
  envPath: string | null;
  setEnv: (hasToken: boolean, path: string | null) => void;
}

export const useConnectionStore = create<ConnectionState>((set) => ({
  status: "disconnected",
  error: null,
  setStatus: (status, error = null) => set({ status, error }),
  dialogOpen: typeof window !== "undefined" && "__TAURI_INTERNALS__" in window,
  setDialogOpen: (dialogOpen) => set({ dialogOpen }),
  envHasToken: false,
  envPath: null,
  setEnv: (envHasToken, envPath) => set({ envHasToken, envPath }),
}));

const MESSAGES: Record<string, string> = {
  unauthorized: "Token rejected.",
  session_expired: "Your session ended (the API restarted or signed you out). Paste the token to sign in again.",
  unreachable: "SIVART API is not reachable. Is it running on 127.0.0.1:8000?",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  base_not_loopback_http: "SIVART_API_URL must be plain http on this machine.",
  not_connected: "Not connected.",
  env_not_found: "No .env found beside the project's pyproject.toml.",
  token_missing: "OWNER_API_TOKEN is not set in .env.",
  env_unreadable: "Could not read .env.",
  env_too_large: "The .env file is unexpectedly large.",
};

export function connectMessage(code: string): string {
  return MESSAGES[code] ?? "Could not connect.";
}
