import { useEffect } from "react";
import { runningCount, useAgentStore } from "../store/useAgentStore";
import { useApprovalStore } from "../store/useApprovalStore";
import { useRunsStore } from "../store/useRunsStore";
import { ipc, isTauri } from "./ipc";

export type TrayStatus = "idle" | "running" | "approval" | "failed";

/** What the tray icon should say, most urgent first: a decision is waiting, a run failed, work is going. */
export function trayStatus(approvals: number, unseenFailures: number, running: number): TrayStatus {
  if (approvals > 0) return "approval";
  if (unseenFailures > 0) return "failed";
  if (running > 0) return "running";
  return "idle";
}

/** Keeps the tray icon's status dot and tooltip in step with the stores (native app only). */
export function useTrayStatus(): void {
  useEffect(() => {
    if (!isTauri()) return;
    let last: TrayStatus | null = null;
    const sync = () => {
      const next = trayStatus(
        useApprovalStore.getState().queue.length,
        useRunsStore.getState().unseenFailed.length,
        runningCount(useAgentStore.getState()),
      );
      if (next === last) return;
      last = next;
      void ipc.setTrayStatus(next).catch(() => undefined);
    };
    sync();
    const offs = [useApprovalStore.subscribe(sync), useRunsStore.subscribe(sync), useAgentStore.subscribe(sync)];
    return () => offs.forEach((off) => off());
  }, []);
}
