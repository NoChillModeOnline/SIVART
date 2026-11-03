import { create } from "zustand";
import type { StdoutEvent } from "../lib/types";

/**
 * High-rate stdout/stderr must not go through React state: every chunk would re-render. Chunks go
 * into a plain queue; the terminal drains it once per animation frame. Zustand state only carries a
 * cheap counter for UI badges, bumped at most once per frame.
 */

export type TermChunk = Pick<StdoutEvent, "stream" | "text">;

const MAX_QUEUE = 5_000; // drop the oldest beyond this if nothing is draining
let queue: TermChunk[] = [];
let listener: (() => void) | null = null;
let scheduled = false;

interface TerminalState {
  /** Total chunks ever received; changes at most once per frame. */
  received: number;
  bump: (n: number) => void;
}

export const useTerminalStore = create<TerminalState>((set) => ({
  received: 0,
  bump: (n) => set((s) => ({ received: s.received + n })),
}));

let pendingBump = 0;

function flushSoon(): void {
  if (scheduled) return;
  scheduled = true;
  const run = () => {
    scheduled = false;
    if (pendingBump > 0) {
      useTerminalStore.getState().bump(pendingBump);
      pendingBump = 0;
    }
    listener?.();
  };
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(run);
  else setTimeout(run, 16);
}

export function pushChunk(chunk: TermChunk): void {
  queue.push(chunk);
  if (queue.length > MAX_QUEUE) queue = queue.slice(-MAX_QUEUE);
  pendingBump += 1;
  flushSoon();
}

/** Take everything queued so far. */
export function drainChunks(): TermChunk[] {
  const out = queue;
  queue = [];
  return out;
}

/** One consumer (the terminal view). Returns an unsubscribe function. */
export function onChunks(fn: () => void): () => void {
  listener = fn;
  if (queue.length > 0) flushSoon();
  return () => {
    if (listener === fn) listener = null;
  };
}

export function resetTerminalQueue(): void {
  queue = [];
  pendingBump = 0;
}
