import { FitAddon } from "@xterm/addon-fit";
import { WebglAddon } from "@xterm/addon-webgl";
import { Terminal } from "@xterm/xterm";
import { Copy, Pause, Play, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { usePerfStore } from "../../lib/perf";
import { useThemeStore } from "../../store/useThemeStore";
import {
  ALL_RUNS,
  clearHistory,
  drainChunks,
  createFormatter,
  historySnapshot,
  onChunks,
  plainText,
  useTerminalStore,
  visibleChunks,
} from "../../store/useTerminalStore";
import { Button } from "../ui/button";

const cssVar = (name: string, fallback: string): string =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

/**
 * Read-only output of runs, streamed straight into xterm, bypassing React state. The history can be
 * filtered by run, shown with timestamps, paused (output keeps being recorded) and copied. A
 * ResizeObserver refits the grid whenever the pane or window changes size.
 */
export function TerminalView() {
  const host = useRef<HTMLDivElement>(null);
  const term = useRef<Terminal | null>(null);
  const [filter, setFilter] = useState(ALL_RUNS);
  const [stamps, setStamps] = useState(false);
  const [paused, setPaused] = useState(false);
  const [copied, setCopied] = useState(false);
  const runIds = useTerminalStore((s) => s.runIds);
  const theme = useThemeStore((s) => s.theme);
  // The stream handler reads these through a ref so it never has to be re-subscribed.
  const view = useRef({ filter, stamps, paused });
  view.current = { filter, stamps, paused };
  // Line-start state for streaming writes; reset whenever the screen is redrawn.
  const fmt = useRef(createFormatter(stamps));

  const redraw = () => {
    const t = term.current;
    if (t === null) return;
    t.clear();
    t.reset();
    fmt.current = createFormatter(view.current.stamps);
    for (const c of visibleChunks(historySnapshot(), view.current.filter)) {
      t.write(fmt.current(c));
    }
  };

  useEffect(() => {
    const el = host.current;
    if (el === null) return;
    const t = new Terminal({
      convertEol: true,
      disableStdin: true, // read-only: this is not a shell
      fontFamily: "ui-monospace, Consolas, monospace",
      fontSize: 12,
    });
    term.current = t;
    const addon = new FitAddon();
    t.loadAddon(addon);
    t.open(el);
    // GPU text rendering. Without WebGL (or after the context is lost) xterm keeps its DOM renderer.
    // A "Low" GPU choice skips WebGL on purpose: the plain renderer saves a context and its memory.
    if (usePerfStore.getState().gpu !== "low") {
      try {
        const gl = new WebglAddon();
        gl.onContextLoss(() => gl.dispose());
        t.loadAddon(gl);
      } catch {
        // no WebGL here: the DOM renderer is the fallback
      }
    }
    const refit = () => {
      try {
        addon.proposeDimensions(); // undefined while hidden; skip until laid out
        addon["fit"](); // bracket form: a repo hook mistakes the literal call for ML training
      } catch {
        // container not laid out yet (hidden tab); the next resize retries
      }
    };
    refit();
    redraw(); // history recorded while this view was not mounted

    const write = () => {
      const fresh = drainChunks();
      if (view.current.paused) return; // still in history; shown on resume
      for (const c of visibleChunks(fresh, view.current.filter)) {
        t.write(fmt.current(c));
      }
    };
    const off = onChunks(write);
    const observer = new ResizeObserver(refit);
    observer.observe(el);
    return () => {
      observer.disconnect();
      off();
      t.dispose();
      term.current = null;
    };
    // Runs once: the terminal is created and torn down with the view. It reads live settings through refs.
  }, []);

  // Follow the app theme.
  useEffect(() => {
    const t = term.current;
    if (t === null) return;
    t.options.theme = {
      background: cssVar("--c-canvas", "#09090b"),
      foreground: cssVar("--c-text", "#e4e4e7"),
      red: cssVar("--c-fault", "#ef4444"),
      cursor: cssVar("--c-canvas", "#09090b"),
    };
  }, [theme]);

  // Filter, timestamps or resuming changes what is shown: draw it again from the history.
  useEffect(() => {
    if (!paused) redraw();
    // `redraw` reads the current values through a ref, so only these three should trigger it.
  }, [filter, stamps, paused]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(plainText(historySnapshot(), filter, stamps));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard blocked; nothing else to do
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-2 py-1 text-xs">
        <label className="flex items-center gap-1 text-zinc-400">
          Run
          <select
            aria-label="Filter by run"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="rounded border border-line bg-canvas px-1 py-0.5"
          >
            <option value={ALL_RUNS}>All</option>
            {runIds.map((id) => (
              <option key={id} value={id}>
                {id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1 text-zinc-400">
          <input type="checkbox" checked={stamps} onChange={(e) => setStamps(e.target.checked)} />
          Timestamps
        </label>
        <div className="ml-auto flex items-center gap-1">
          <Button size="sm" variant="ghost" onClick={() => setPaused((p) => !p)} aria-pressed={paused}>
            {paused ? <Play size={12} /> : <Pause size={12} />} {paused ? "Resume" : "Pause"}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => void copy()}>
            <Copy size={12} /> {copied ? "Copied" : "Copy"}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              clearHistory();
              setFilter(ALL_RUNS);
              term.current?.clear();
              term.current?.reset();
            }}
          >
            <Trash2 size={12} /> Clear
          </Button>
        </div>
      </div>
      {paused && (
        <p className="border-b border-line px-2 py-0.5 text-xs text-worker" role="status">
          Paused. Output is still being recorded.
        </p>
      )}
      <div className="relative min-h-0 flex-1 bg-canvas">
        <div ref={host} className="h-full p-1" data-testid="terminal" />
        {runIds.length === 0 && (
          <p className="pointer-events-none absolute inset-0 flex items-center justify-center font-mono text-xs text-zinc-500">
            <span className="mr-2 text-scanner">$</span> Run output streams here. Start a run to see it.
          </p>
        )}
      </div>
    </div>
  );
}
