import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { NAV } from "./nav";

interface Props {
  open: boolean;
  onClose: () => void;
  onToggleTheme: () => void;
  onSignOut: () => void;
}

interface Command {
  label: string;
  run: () => void;
}

/** A native <dialog>: focus is trapped, Escape closes it, and it needs no extra library. */
export function CommandPalette({ open, onClose, onToggleTheme, onSignOut }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const navigate = useNavigate();
  const [query, setQuery] = useState("");

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) {
      setQuery("");
      element.showModal();
    }
    if (!open && element.open) element.close();
  }, [open]);

  const commands = useMemo<Command[]>(
    () => [
      ...NAV.filter((item) => !item.deferred).map((item) => ({
        label: `Go to ${item.label}`,
        run: () => navigate(item.to),
      })),
      { label: "Toggle theme", run: onToggleTheme },
      { label: "Sign out", run: onSignOut },
    ],
    [navigate, onToggleTheme, onSignOut],
  );
  const shown = commands.filter((c) => c.label.toLowerCase().includes(query.trim().toLowerCase()));

  const choose = (command: Command) => {
    onClose();
    command.run();
  };

  return (
    <dialog
      ref={dialog}
      aria-label="Command palette"
      onClose={onClose}
      className="m-auto w-full max-w-md rounded-lg border border-border bg-panel p-0 text-text"
    >
      <div className="p-3">
        <input
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            const first = shown[0];
            if (event.key === "Enter" && first) choose(first);
          }}
          placeholder="Type a command…"
          aria-label="Command"
          className="w-full rounded-md border border-border bg-bg px-3 py-2"
        />
        <ul className="mt-2 flex max-h-64 flex-col overflow-auto">
          {shown.map((command) => (
            <li key={command.label}>
              <button
                type="button"
                onClick={() => choose(command)}
                className="w-full rounded-md px-3 py-2 text-left hover:bg-panel-2"
              >
                {command.label}
              </button>
            </li>
          ))}
          {shown.length === 0 && <li className="px-3 py-2 text-muted">No matching command</li>}
        </ul>
      </div>
    </dialog>
  );
}
