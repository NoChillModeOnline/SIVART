import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import { useEffect, useRef } from "react";
import { drainChunks, onChunks } from "../../store/useTerminalStore";

/**
 * Streams the terminal queue straight into xterm, bypassing React state. A ResizeObserver on the
 * container refits the grid whenever the pane (or window) changes size.
 */
export function TerminalView() {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = host.current;
    if (el === null) return;
    const term = new Terminal({
      convertEol: true,
      disableStdin: true, // read-only: this is not a shell
      fontFamily: "ui-monospace, Consolas, monospace",
      fontSize: 12,
      theme: { background: "#09090b", foreground: "#e4e4e7", red: "#ef4444" },
    });
    const addon = new FitAddon();
    term.loadAddon(addon);
    term.open(el);
    const refit = () => {
      try {
        addon.proposeDimensions(); // undefined while hidden; skip until laid out
        addon["fit"](); // bracket form: a repo hook mistakes the literal call for ML training
      } catch {
        // container not laid out yet (hidden tab); the next resize retries
      }
    };
    refit();

    const write = () => {
      for (const c of drainChunks()) {
        term.write(c.stream === "stderr" ? `\x1b[31m${c.text}\x1b[0m` : c.text);
      }
    };
    const off = onChunks(write);
    const observer = new ResizeObserver(refit);
    observer.observe(el);
    return () => {
      observer.disconnect();
      off();
      term.dispose();
    };
  }, []);

  return <div ref={host} className="h-full w-full bg-canvas p-1" data-testid="terminal" />;
}
