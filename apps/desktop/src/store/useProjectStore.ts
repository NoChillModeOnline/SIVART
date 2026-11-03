import { create } from "zustand";

interface ProjectState {
  /** Folders the API lets skills read; null until it has answered. */
  apiRoots: string[] | null;
  /** Folders this app may read for context files (SIVART_APPROVED_ROOTS). */
  desktopRoots: string[];
  setApiRoots: (roots: string[] | null) => void;
  setDesktopRoots: (roots: string[]) => void;
}

export const useProjectStore = create<ProjectState>((set) => ({
  apiRoots: null,
  desktopRoots: [],
  setApiRoots: (apiRoots) => set({ apiRoots }),
  setDesktopRoots: (desktopRoots) => set({ desktopRoots }),
}));
