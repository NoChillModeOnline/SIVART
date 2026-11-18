import * as Dialog from "@radix-ui/react-dialog";
import { useMemo, useState } from "react";
import type { Autonomy } from "../lib/types";
import { haltAll } from "../lib/halt";
import { EFFECTS, usePerfStore } from "../lib/perf";
import { speechSupported, useVoiceStore } from "../lib/speech";
import { useAgentStore } from "../store/useAgentStore";
import { useIntegrationsStore } from "../store/useIntegrationsStore";
import { THEMES, THEME_LABEL, useThemeStore } from "../store/useThemeStore";
import { useUiStore } from "../store/useUiStore";

interface Command {
  id: string;
  label: string;
  run: () => void;
}

export function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [query, setQuery] = useState("");
  const setAutonomy = useAgentStore((s) => s.setAutonomy);
  const setRunOpen = useUiStore((s) => s.setRunDialogOpen);
  const toggleLeft = useUiStore((s) => s.toggleLeft);
  const setShortcutsOpen = useUiStore((s) => s.setShortcutsOpen);
  const setTheme = useThemeStore((s) => s.setTheme);
  const autoRead = useVoiceStore((s) => s.autoRead);
  const setAutoRead = useVoiceStore((s) => s.setAutoRead);
  const setEffects = usePerfStore((s) => s.setEffects);
  const setPerfOpen = usePerfStore((s) => s.setDialogOpen);
  const setIntegrationsOpen = useIntegrationsStore((s) => s.setOpen);

  const commands = useMemo<Command[]>(() => {
    const level = (a: Autonomy, label: string): Command => ({
      id: `autonomy-${a}`,
      label: `Autonomy: ${label}`,
      run: () => setAutonomy(a),
    });
    return [
      { id: "run", label: "Start a run", run: () => setRunOpen(true) },
      { id: "left", label: "Toggle context pane", run: toggleLeft },
      { id: "integrations", label: "Open integrations", run: () => setIntegrationsOpen(true) },
      { id: "keys", label: "Show keyboard shortcuts", run: () => setShortcutsOpen(true) },
      ...(speechSupported()
        ? [{ id: "read-aloud", label: `Read reports aloud: ${autoRead ? "turn off" : "turn on"}`, run: () => setAutoRead(!autoRead) }]
        : []),
      ...THEMES.map((t): Command => ({ id: `theme-${t}`, label: `Theme: ${THEME_LABEL[t]}`, run: () => setTheme(t) })),
      { id: "perf", label: "Performance settings", run: () => setPerfOpen(true) },
      ...EFFECTS.map((e): Command => ({ id: `fx-${e}`, label: `Effects: ${e.charAt(0).toUpperCase()}${e.slice(1)}`, run: () => setEffects(e) })),
      level("manual", "Manual"),
      level("semi-autonomous", "Semi-Auto"),
      level("full", "Full"),
      { id: "halt", label: "Halt all agents", run: () => void haltAll() },
    ];
  }, [setAutonomy, setRunOpen, toggleLeft, setShortcutsOpen, setTheme, setEffects, setPerfOpen, setIntegrationsOpen, autoRead, setAutoRead]);

  const shown = commands.filter((c) => c.label.toLowerCase().includes(query.toLowerCase()));

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/60" />
        <Dialog.Content className="pop-in fixed z-[1001] top-24 left-1/2 w-[28rem] max-w-[92vw] -translate-x-1/2 rounded-lg border border-line bg-pane p-2 shadow-2xl">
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
            {shown.length === 0 && <li className="p-2 text-xs text-zinc-400">No match.</li>}
          </ul>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
