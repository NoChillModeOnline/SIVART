import { create } from "zustand";

interface ArtifactState {
  /** Raw widget JSON streamed by agents. Validated by parseWidget before anything is drawn. */
  payloads: unknown[];
  setPayloads: (payloads: unknown[]) => void;
}

export const useArtifactStore = create<ArtifactState>((set) => ({
  payloads: [],
  setPayloads: (payloads) => set({ payloads }),
}));
