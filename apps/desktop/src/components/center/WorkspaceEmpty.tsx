import { ListChecks, Play, Plug, SquareTerminal } from "lucide-react";
import { useConnectionStore } from "../../store/useConnectionStore";
import { useUiStore } from "../../store/useUiStore";
import { Button } from "../ui/button";

const HINTS: [string, string][] = [
  ["Ctrl K", "Command palette"],
  ["?", "Show shortcuts"],
  ["Esc Esc", "Halt all runs"],
  ["F6", "Move between panes"],
];

/** The centre of the window while nothing is happening: one calm surface instead of three empty ones. */
export function WorkspaceEmpty() {
  const setRunOpen = useUiStore((s) => s.setRunDialogOpen);
  const connected = useConnectionStore((s) => s.status) === "connected";
  const setConnectOpen = useConnectionStore((s) => s.setDialogOpen);
  const setBottomTab = useUiStore((s) => s.setBottomTab);
  return (
    <div className="flex h-full flex-col items-center justify-center gap-6 p-8 text-center" data-testid="workspace-empty">
      <div className="space-y-2">
        <h3 className="font-display text-2xl font-semibold tracking-tight">Nothing running</h3>
        <p className="mx-auto max-w-md text-sm leading-relaxed text-zinc-400">
          Start a run and its output, charts and any approval that needs your decision appear here.
        </p>
      </div>
      <div className="flex items-center gap-2">
        <Button variant="primary" onClick={() => setRunOpen(true)}>
          <Play size={13} /> Start a run
        </Button>
        {!connected && (
          <Button onClick={() => setConnectOpen(true)}>
            <Plug size={13} /> Connect
          </Button>
        )}
      </div>
      {/* Opening either tab brings the full workspace back, so they are never out of reach while idle. */}
      <div className="flex items-center gap-2">
        <Button variant="ghost" onClick={() => setBottomTab("runs")}>
          <ListChecks size={13} /> Runs
        </Button>
        <Button variant="ghost" onClick={() => setBottomTab("coding")}>
          <SquareTerminal size={13} /> Coding Agents
        </Button>
      </div>
      <dl className="grid grid-cols-2 gap-x-8 gap-y-2 text-xs">
        {HINTS.map(([keys, what]) => (
          <div key={keys} className="flex items-center gap-3">
            <dt>
              <kbd className="rounded border border-line bg-canvas px-1.5 py-0.5 font-mono text-[11px] text-zinc-300">{keys}</kbd>
            </dt>
            <dd className="text-zinc-400">{what}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
