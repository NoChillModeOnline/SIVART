import * as Dialog from "@radix-ui/react-dialog";
import { useMemo, useState } from "react";
import type { Autonomy } from "../lib/types";
import { haltAll } from "../lib/halt";
import { useAgentStore } from "../store/useAgentStore";

export type CenterTab = "artifacts" | "diff" | "terminal" | "pipeline";

interface Command {
  id: string;
  label: string;
  run: () => void;
}

export function CommandPalette({
  open,
  onOpenChange,
  onTab,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onTab: (tab: CenterTab) => void;
}) {
  const [query, setQuery] = useState("");
  const setAutonomy = useAgentStore((s) => s.setAutonomy);

  const commands = useMemo<Command[]>(() => {
    const tab = (id: CenterTab, label: string): Command => ({ id, label: `Go to ${label}`, run: () => onTab(id) });
    const level = (a: Autonomy, label: string): Command => ({
      id: `autonomy-${a}`,
      label: `Autonomy: ${label}`,
      run: () => setAutonomy(a),
    });
    return [
      tab("artifacts", "Artifact canvas"),
      tab("diff", "Diff view"),
      tab("terminal", "Terminal"),
      tab("pipeline", "Pipeline graph"),
      level("manual", "Manual"),
      level("semi-autonomous", "Semi-Auto"),
      level("full", "Full"),
      { id: "halt", label: "Halt all agents", run: () => void haltAll() },
    ];
  }, [onTab, setAutonomy]);

  const shown = commands.filter((c) => c.label.toLowerCase().includes(query.toLowerCase()));

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-black/60" />
        <Dialog.Content className="fixed top-24 left-1/2 w-[28rem] max-w-[92vw] -translate-x-1/2 rounded-lg border border-line bg-pane p-2 shadow-2xl">
          <Dialog.Title className="sr-only">Command palette</Dialog.Title>
          <Dialog.Description className="sr-only">Type to filter commands, Enter to run.</Dialog.Description>
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && shown[0] !== undefined) {
                shown[0].run();
                setQuery("");
                onOpenChange(false);
              }
            }}
            placeholder="Type a command"
            aria-label="Command"
            className="w-full rounded border border-line bg-canvas p-2 text-sm outline-none focus:border-scanner"
          />
          <ul className="mt-2 max-h-64 overflow-auto">
            {shown.map((c) => (
              <li key={c.id}>
                <button
                  className="w-full rounded px-2 py-1.5 text-left text-xs hover:bg-zinc-800"
                  onClick={() => {
                    c.run();
                    setQuery("");
                    onOpenChange(false);
                  }}
                >
                  {c.label}
                </button>
              </li>
            ))}
            {shown.length === 0 && <li className="p-2 text-xs text-zinc-500">No match.</li>}
          </ul>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
