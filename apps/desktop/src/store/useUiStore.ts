import { create } from "zustand";

export type BottomTab = "terminal" | "runs";

const LEFT_KEY = "sivart.leftOpen";

function readLeftOpen(): boolean {
  try {
    return localStorage.getItem(LEFT_KEY) !== "0";
  } catch {
    return true; // storage blocked: default open, just not remembered
  }
}

interface UiState {
  runDialogOpen: boolean;
  setRunDialogOpen: (open: boolean) => void;
  shortcutsOpen: boolean;
  setShortcutsOpen: (open: boolean) => void;
  bottomTab: BottomTab;
  setBottomTab: (tab: BottomTab) => void;
  /** The context column; remembered between launches. */
  leftOpen: boolean;
  toggleLeft: () => void;
}

export const useUiStore = create<UiState>((set, get) => ({
  runDialogOpen: false,
  setRunDialogOpen: (runDialogOpen) => set({ runDialogOpen }),
  shortcutsOpen: false,
  setShortcutsOpen: (shortcutsOpen) => set({ shortcutsOpen }),
  bottomTab: "terminal",
  setBottomTab: (bottomTab) => set({ bottomTab }),
  leftOpen: readLeftOpen(),
  toggleLeft: () => {
    const next = !get().leftOpen;
    try {
      localStorage.setItem(LEFT_KEY, next ? "1" : "0");
    } catch {
      // not remembered
    }
    set({ leftOpen: next });
  },
}));
