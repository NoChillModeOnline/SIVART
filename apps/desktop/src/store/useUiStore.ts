import { create } from "zustand";

interface UiState {
  runDialogOpen: boolean;
  setRunDialogOpen: (open: boolean) => void;
}

export const useUiStore = create<UiState>((set) => ({
  runDialogOpen: false,
  setRunDialogOpen: (runDialogOpen) => set({ runDialogOpen }),
}));
