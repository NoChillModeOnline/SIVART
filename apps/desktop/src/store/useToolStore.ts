import { create } from "zustand";
import type { ContextManifest, McpServerStatusEvent } from "../lib/types";

interface ToolState {
  servers: Record<string, McpServerStatusEvent>;
  manifest: ContextManifest | null;
  setServer: (event: McpServerStatusEvent) => void;
  setManifest: (manifest: ContextManifest | null) => void;
}

export const useToolStore = create<ToolState>((set) => ({
  servers: {},
  manifest: null,
  setServer: (event) => set((s) => ({ servers: { ...s.servers, [event.server]: event } })),
  setManifest: (manifest) => set({ manifest }),
}));
