import { create } from "zustand";
import { ipc } from "../lib/ipc";
import type { WorkOrderSummary } from "../lib/types";

interface WorkOrdersState {
  orders: WorkOrderSummary[];
  /** True once a list has arrived at least once, so "empty" is never shown before the first answer. */
  loaded: boolean;
  /** Reason code of the last failed refresh; the earlier list stays on screen. */
  error: string | null;
  refresh: () => Promise<void>;
}

export const useWorkOrdersStore = create<WorkOrdersState>((set) => ({
  orders: [],
  loaded: false,
  error: null,
  refresh: async () => {
    try {
      set({ orders: await ipc.workOrders(), loaded: true, error: null });
    } catch (e) {
      set({ error: typeof e === "string" ? e : "unknown" });
    }
  },
}));
