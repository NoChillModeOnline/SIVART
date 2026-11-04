import { create } from "zustand";

/**
 * High-rate stdout/stderr must not go through React state: every chunk would re-render. Chunks go
 * into a plain history array plus a "not yet written" queue; the terminal drains the queue once per
 * animation frame. Zustand state only carries cheap counters and the list of run ids seen.
 */

export interface TermChunk {
  run_id: string;
  stream: "stdout" | "stderr";
  text: string;
  /** Epoch milliseconds when it arrived. */
  at: number;
}

const MAX_HISTORY = 5_000; // oldest chunks fall off beyond this
let history: TermChunk[] = [];
let queue: TermChunk[] = [];
let listener: (() => void) | null = null;
let scheduled = false;
let pendingBump = 0;

interface TerminalState {
  /** Total chunks ever received; changes at most once per frame. */
  received: number;
  /** Run ids that have produced output, oldest first, for the filter. */
  runIds: string[];
  bump: (n: number) => void;
  addRunId: (id: string) => void;
  resetRunIds: () => void;
}

export const useTerminalStore = create<TerminalState>((set) => ({
  received: 0,
  runIds: [],
  bump: (n) => set((s) => ({ received: s.received + n })),
  addRunId: (id) => set((s) => (s.runIds.includes(id) ? s : { runIds: [...s.runIds, id].slice(-20) })),
  resetRunIds: () => set({ runIds: [] }),
}));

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

// Control characters (C0 except \n and \t, DEL, C1) and lone carriage returns, on purpose: model text must not
// drive the terminal (clear the screen, move the cursor, open OSC links). CRLF survives. The Rust side strips
// too; this is the second line of defence. Colour is added later, in formatChunk, so it is not affected.
const CONTROLS = /\r(?!\n)|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/g;

/** Remove terminal control characters from text that did not come from this app. */
export const stripControls = (text: string): string => text.replace(CONTROLS, "");

export function pushChunk(chunk: Omit<TermChunk, "at"> & { at?: number }): void {
  const full: TermChunk = { ...chunk, text: stripControls(chunk.text), at: chunk.at ?? Date.now() };
  history.push(full);
  if (history.length > MAX_HISTORY) history = history.slice(-MAX_HISTORY);
  queue.push(full);
  if (queue.length > MAX_HISTORY) queue = queue.slice(-MAX_HISTORY);
  if (!useTerminalStore.getState().runIds.includes(full.run_id)) {
    useTerminalStore.getState().addRunId(full.run_id);
  }
  pendingBump += 1;
  flushSoon();
}

/** Take everything not yet written. */
export function drainChunks(): TermChunk[] {
  const out = queue;
  queue = [];
  return out;
}

export function historySnapshot(): TermChunk[] {
  return history;
}

export function clearHistory(): void {
  history = [];
  queue = [];
  useTerminalStore.getState().resetRunIds();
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
  history = [];
  queue = [];
  pendingBump = 0;
  useTerminalStore.getState().resetRunIds();
}

// ---- Presentation (pure, so it can be tested) -----------------------------------------------

export const ALL_RUNS = "all";

const pad = (n: number) => String(n).padStart(2, "0");
export function clock(ms: number): string {
  const d = new Date(ms);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

const NEWLINE = "\n";
const RED = "\x1b[31m";
const RESET = "\x1b[0m";

/** The text a chunk shows: stderr in crimson, an optional [HH:MM:SS] prefix at the start of a line. */
export function formatChunk(c: TermChunk, timestamps: boolean, atLineStart = true): string {
  const body = timestamps && atLineStart ? `[${clock(c.at)}] ${c.text}` : c.text;
  return c.stream === "stderr" ? `${RED}${body}${RESET}` : body;
}

/**
 * A formatter that remembers whether the last chunk ended a line, so a sentence that arrives in
 * small pieces gets one timestamp, not one per piece. Use one per redraw or copy, in order.
 */
export function createFormatter(timestamps: boolean): (c: TermChunk) => string {
  let atLineStart = true;
  return (c) => {
    const out = formatChunk(c, timestamps, atLineStart);
    atLineStart = c.text.endsWith(NEWLINE);
    return out;
  };
}

export function visibleChunks(chunks: TermChunk[], runFilter: string): TermChunk[] {
  return runFilter === ALL_RUNS ? chunks : chunks.filter((c) => c.run_id === runFilter);
}

// Matches the colour escape codes this file adds (ESC is a control character, on purpose).
const ANSI = /\x1b\[[0-9;]*m/g;

/** Plain text of what is shown, for the clipboard. */
export function plainText(chunks: TermChunk[], runFilter: string, timestamps: boolean): string {
  const fmt = createFormatter(timestamps);
  return visibleChunks(chunks, runFilter)
    .map((c) => fmt(c).replace(ANSI, "").replaceAll("\r\n", NEWLINE))
    .join("");
}
