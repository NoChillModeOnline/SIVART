import { usePerfStore } from "../lib/perf";
import { Blocks, CalendarDays, ClipboardList, Contrast, Gauge, Keyboard, Moon, PanelLeft, Plug, Search, Sun } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { needsActionCount } from "../lib/workorders";
import { useWorkOrdersStore } from "../store/useWorkOrdersStore";
import { cn } from "../lib/utils";
import { useIntegrationsStore } from "../store/useIntegrationsStore";
import { THEME_LABEL, useThemeStore } from "../store/useThemeStore";
import { useUiStore } from "../store/useUiStore";

function RailButton({
  label,
  active,
  disabled,
  badge = 0,
  onClick,
  children,
}: {
  label: string;
  active?: boolean;
  /** A count shown on the corner; the label should say it too. */
  badge?: number;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      aria-label={label}
      title={label}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "relative flex h-9 w-9 items-center justify-center rounded-md text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 disabled:pointer-events-none disabled:opacity-40",
        active && "bg-zinc-800 text-scanner",
      )}
    >
      {children}
      {badge > 0 && (
        <span aria-hidden className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-planner px-1 text-center text-[11px] font-semibold leading-4 text-black">
          {badge}
        </span>
      )}
    </button>
  );
}

const ORDERS_BADGE_POLL_MS = 15_000;

const THEME_ICON = { dark: Moon, light: Sun, contrast: Contrast } as const;

/** Only controls that do something: no placeholder icons. */
export function IconRail({
  leftOpen,
  leftDisabled = false,
  onToggleLeft,
  onPalette,
  onConnect,
}: {
  leftOpen: boolean;
  /** True when the window is too narrow for the context pane. */
  leftDisabled?: boolean;
  onToggleLeft: () => void;
  onPalette: () => void;
  onConnect: () => void;
}) {
  const theme = useThemeStore((s) => s.theme);
  const cycleTheme = useThemeStore((s) => s.cycle);
  const setShortcutsOpen = useUiStore((s) => s.setShortcutsOpen);
  const setPerfOpen = usePerfStore((s) => s.setDialogOpen);
  const setIntegrationsOpen = useIntegrationsStore((s) => s.setOpen);
  const calendarOpen = useUiStore((s) => s.calendarOpen);
  const setCalendarOpen = useUiStore((s) => s.setCalendarOpen);
  const workOrdersOpen = useUiStore((s) => s.workOrdersOpen);
  const setWorkOrdersOpen = useUiStore((s) => s.setWorkOrdersOpen);
  const waiting = useWorkOrdersStore((s) => needsActionCount(s.orders));
  const refreshOrders = useWorkOrdersStore((s) => s.refresh);
  // The badge needs the list even while the view is closed, so ask now and then (never while hidden).
  useEffect(() => {
    const poll = () => {
      if (document.visibilityState === "visible") void refreshOrders();
    };
    poll();
    const timer = setInterval(poll, ORDERS_BADGE_POLL_MS);
    return () => clearInterval(timer);
  }, [refreshOrders]);
  const ThemeIcon = THEME_ICON[theme];
  return (
    <nav aria-label="Tools" className="flex w-11 shrink-0 flex-col items-center gap-1 py-1">
      <RailButton
        label={leftDisabled ? "Context pane (window too narrow)" : "Toggle context pane"}
        active={leftOpen}
        disabled={leftDisabled}
        onClick={onToggleLeft}
      >
        <PanelLeft size={18} />
      </RailButton>
      <RailButton label="Command palette (Ctrl+K)" onClick={onPalette}>
        <Search size={18} />
      </RailButton>
      <RailButton label="Calendar" active={calendarOpen} onClick={() => setCalendarOpen(!calendarOpen)}>
        <CalendarDays size={18} />
      </RailButton>
      <RailButton
        label={waiting > 0 ? `Work orders (${waiting} need action)` : "Work orders"}
        active={workOrdersOpen}
        badge={waiting}
        onClick={() => setWorkOrdersOpen(!workOrdersOpen)}
      >
        <ClipboardList size={18} />
      </RailButton>
      <RailButton label="Integrations" onClick={() => setIntegrationsOpen(true)}>
        <Blocks size={18} />
      </RailButton>
      <div className="mt-auto flex flex-col items-center gap-1">
        <RailButton label="Performance settings" onClick={() => setPerfOpen(true)}>
          <Gauge size={18} />
        </RailButton>
        <RailButton label="Keyboard shortcuts (?)" onClick={() => setShortcutsOpen(true)}>
          <Keyboard size={18} />
        </RailButton>
        <RailButton label={`Theme: ${THEME_LABEL[theme]}. Click to change`} onClick={cycleTheme}>
          <ThemeIcon size={18} />
        </RailButton>
        <RailButton label="Connection" onClick={onConnect}>
          <Plug size={18} />
        </RailButton>
      </div>
    </nav>
  );
}
