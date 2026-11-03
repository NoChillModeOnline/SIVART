import { create } from "zustand";

interface ProjectState {
  /** Folders the API lets skills read; null until it has answered. */
  apiRoots: string[] | null;
  /** Folders this app may read for context files (SIVART_APPROVED_ROOTS). */
  desktopRoots: string[];
  /** Reason code when asking the API for its folders failed (not_found = an older API without /roots). */
  apiRootsError: string | null;
  setApiRootsError: (code: string | null) => void;
  setApiRoots: (roots: string[] | null) => void;
  setDesktopRoots: (roots: string[]) => void;
}

export const useProjectStore = create<ProjectState>((set) => ({
  apiRoots: null,
  desktopRoots: [],
  apiRootsError: null,
  setApiRootsError: (apiRootsError) => set({ apiRootsError }),
  setApiRoots: (apiRoots) => set({ apiRoots, apiRootsError: null }),
  setDesktopRoots: (desktopRoots) => set({ desktopRoots }),
}));
