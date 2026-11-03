import { useAgentStore } from "../store/useAgentStore";
import { ipc } from "./ipc";

/**
 * Emergency halt. The UI flips to halted immediately (fail safe), then asks the backend to cancel
 * every run. Returns false if the backend could not be told, so the caller can warn the user.
 */
export async function haltAll(): Promise<boolean> {
  useAgentStore.getState().markHalted();
  try {
    await ipc.haltAllAgents();
    return true;
  } catch {
    return false;
  }
}

/** Detects two Escape presses within `windowMs`. Pure so it can be tested with fake time. */
export function createDoubleTap(windowMs: number, onDouble: () => void): (now: number) => void {
  let last = Number.NEGATIVE_INFINITY;
  return (now) => {
    if (now - last <= windowMs) {
      last = Number.NEGATIVE_INFINITY;
      onDouble();
    } else {
      last = now;
    }
  };
}
