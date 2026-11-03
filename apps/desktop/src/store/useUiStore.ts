import { create } from "zustand";

export type BottomTab = "terminal" | "runs";

interface UiState {
  runDialogOpen: boolean;
  setRunDialogOpen: (open: boolean) => void;
  bottomTab: BottomTab;
  setBottomTab: (tab: BottomTab) => void;
}

export const useUiStore = create<UiState>((set) => ({
  runDialogOpen: false,
  setRunDialogOpen: (runDialogOpen) => set({ runDialogOpen }),
  bottomTab: "terminal",
  setBottomTab: (bottomTab) => set({ bottomTab }),
}));
