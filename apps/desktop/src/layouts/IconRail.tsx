import { PanelLeft, Plug, Search } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../lib/utils";

function RailButton({
  label,
  active,
  onClick,
  children,
}: {
  label: string;
  active?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      aria-label={label}
      title={label}
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "flex h-9 w-9 items-center justify-center rounded-md text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-2 focus-visible:outline-scanner",
        active && "bg-zinc-800 text-scanner",
      )}
    >
      {children}
    </button>
  );
}

/** Only controls that do something: no placeholder icons. */
export function IconRail({
  leftOpen,
  onToggleLeft,
  onPalette,
  onConnect,
}: {
  leftOpen: boolean;
  onToggleLeft: () => void;
  onPalette: () => void;
  onConnect: () => void;
}) {
  return (
    <nav aria-label="Tools" className="flex w-11 shrink-0 flex-col items-center gap-1 py-1">
      <RailButton label="Toggle context pane" active={leftOpen} onClick={onToggleLeft}>
        <PanelLeft size={18} />
      </RailButton>
      <RailButton label="Command palette (Ctrl+K)" onClick={onPalette}>
        <Search size={18} />
      </RailButton>
      <div className="mt-auto">
        <RailButton label="Connection" onClick={onConnect}>
          <Plug size={18} />
        </RailButton>
      </div>
    </nav>
  );
}
