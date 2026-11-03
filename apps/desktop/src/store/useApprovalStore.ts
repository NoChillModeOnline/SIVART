import { create } from "zustand";
import type { ApprovalRequest } from "../lib/types";

interface ApprovalState {
  queue: ApprovalRequest[];
  /** Low-risk only: skip the prompt for this kind during this session. Never applies to medium/critical. */
  trustedKinds: string[];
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
  enqueue: (request) =>
    set((s) =>
      s.queue.some((r) => r.id === request.id) ? s : { queue: [...s.queue, request] },
    ),
  resolve: (id) => set((s) => ({ queue: s.queue.filter((r) => r.id !== id) })),
  setPending: (queue) => set({ queue }),
  trust: (kind) =>
    set((s) => (s.trustedKinds.includes(kind) ? s : { trustedKinds: [...s.trustedKinds, kind] })),
}));
