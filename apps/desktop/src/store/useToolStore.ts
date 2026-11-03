import { create } from "zustand";
import type { ContextManifest, McpServerStatusEvent } from "../lib/types";

interface ToolState {
  servers: Record<string, McpServerStatusEvent>;
  manifest: ContextManifest | null;
  /** Reason code when the context folder could not be read; null when it was read (or not tried). */
  manifestError: string | null;
  setServer: (event: McpServerStatusEvent) => void;
  setManifest: (manifest: ContextManifest | null, error?: string | null) => void;
}

const CONTEXT_MESSAGES: Record<string, string> = {
  path_denied: "This folder is not approved. Set SIVART_APPROVED_ROOTS to it and restart the app.",
  path_unreadable: "This folder does not exist or cannot be read.",
  not_a_directory: "This path is not a folder.",
};

export function contextMessage(code: string): string {
  return CONTEXT_MESSAGES[code] ?? "Could not read the project folder.";
}

export const useToolStore = create<ToolState>((set) => ({
  servers: {},
  manifest: null,
  manifestError: null,
  setServer: (event) => set((s) => ({ servers: { ...s.servers, [event.server]: event } })),
  setManifest: (manifest, error = null) => set({ manifest, manifestError: error }),
}));
