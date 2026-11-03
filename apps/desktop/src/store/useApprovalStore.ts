import { create } from "zustand";
import type { ApprovalRequest } from "../lib/types";

interface ApprovalState {
  queue: ApprovalRequest[];
  /** Low-risk only: skip the prompt for this kind during this session. Never applies to medium/critical. */
  trustedKinds: string[];
  /** Whether the decision dialog is showing. "Decide later" hides it; a new request shows it again. */
  modalOpen: boolean;
  setModalOpen: (open: boolean) => void;
  enqueue: (request: ApprovalRequest) => void;
  resolve: (id: string) => void;
  /** Replace the queue with the API's current pending set (drops ones decided elsewhere). */
  setPending: (items: ApprovalRequest[]) => void;
  trust: (kind: string) => void;
}

/** The UI never auto-approves anything above low risk, whatever the autonomy level says. */
export function canBypass(request: ApprovalRequest): boolean {
  return request.risk === "low";
}

export const useApprovalStore = create<ApprovalState>((set) => ({
  queue: [],
  trustedKinds: [],
  modalOpen: true,
  setModalOpen: (modalOpen) => set({ modalOpen }),
  enqueue: (request) =>
    set((s) =>
      s.queue.some((r) => r.id === request.id) ? s : { queue: [...s.queue, request], modalOpen: true },
    ),
  resolve: (id) => set((s) => ({ queue: s.queue.filter((r) => r.id !== id) })),
  setPending: (items) =>
    set((s) => {
      const known = new Set(s.queue.map((r) => r.id));
      // Something we have not shown yet arrived: bring the dialog back even if it was set aside.
      return { queue: items, modalOpen: s.modalOpen || items.some((r) => !known.has(r.id)) };
    }),
  trust: (kind) =>
    set((s) => (s.trustedKinds.includes(kind) ? s : { trustedKinds: [...s.trustedKinds, kind] })),
}));
