import { create } from "zustand";
import type { RunSummary } from "../lib/types";

interface RunsState {
  runs: RunSummary[];
  selectedId: string | null;
  /** Ids of runs that failed since the owner last looked at the Runs tab. */
  unseenFailed: string[];
  /** False until the first list arrives: that one is history and raises no alerts. */
  loaded: boolean;
  /** Reason code when the last refresh failed (the list shown is then the last good one); null = fine. */
  listError: string | null;
  setRuns: (runs: RunSummary[]) => void;
  setListError: (reason: string | null) => void;
  select: (id: string | null) => void;
  markFailuresSeen: () => void;
  addUnseenFailure: (id: string) => void;
}

export const useRunsStore = create<RunsState>((set) => ({
  runs: [],
  selectedId: null,
  unseenFailed: [],
  loaded: false,
  listError: null,
  setRuns: (runs) => set({ runs, loaded: true }),
  setListError: (listError) => set({ listError }),
  select: (selectedId) => set({ selectedId }),
  markFailuresSeen: () => set({ unseenFailed: [] }),
  addUnseenFailure: (id) =>
    set((s) => (s.unseenFailed.includes(id) ? s : { unseenFailed: [...s.unseenFailed, id] })),
}));
