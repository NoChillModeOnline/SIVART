import { create } from "zustand";

export type BottomTab = "terminal" | "runs" | "coding";
export type DagView = "2d" | "3d";

const LEFT_KEY = "sivart.leftOpen";
const DAG_KEY = "sivart.dagView";

function readLeftOpen(): boolean {
  try {
    return localStorage.getItem(LEFT_KEY) !== "0";
  } catch {
    return true; // storage blocked: default open, just not remembered
  }
}

function readDagView(): DagView {
  try {
    return localStorage.getItem(DAG_KEY) === "3d" ? "3d" : "2d";
  } catch {
    return "2d";
  }
}

interface UiState {
  runDialogOpen: boolean;
  setRunDialogOpen: (open: boolean) => void;
  shortcutsOpen: boolean;
  setShortcutsOpen: (open: boolean) => void;
  /** The calendar fills the centre while open. */
  calendarOpen: boolean;
  setCalendarOpen: (open: boolean) => void;
  /** The work-order view fills the centre while open. */
  workOrdersOpen: boolean;
  setWorkOrdersOpen: (open: boolean) => void;
  bottomTab: BottomTab;
  setBottomTab: (tab: BottomTab) => void;
  /** The context column; remembered between launches. */
  leftOpen: boolean;
  toggleLeft: () => void;
  /** Flat 2D graph or the WebGL scene; remembered between launches. */
  dagView: DagView;
  setDagView: (view: DagView) => void;
}

export const useUiStore = create<UiState>((set, get) => ({
  runDialogOpen: false,
  setRunDialogOpen: (runDialogOpen) => set({ runDialogOpen }),
  shortcutsOpen: false,
  setShortcutsOpen: (shortcutsOpen) => set({ shortcutsOpen }),
  calendarOpen: false,
  setCalendarOpen: (calendarOpen) => set({ calendarOpen, ...(calendarOpen ? { workOrdersOpen: false } : {}) }),
  workOrdersOpen: false,
  setWorkOrdersOpen: (workOrdersOpen) => set({ workOrdersOpen, ...(workOrdersOpen ? { calendarOpen: false } : {}) }),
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
  dagView: readDagView(),
  setDagView: (dagView) => {
    try {
      localStorage.setItem(DAG_KEY, dagView);
    } catch {
      // not remembered
    }
    set({ dagView });
  },
}));
