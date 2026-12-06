import { LogOut, Moon, OctagonX, PanelLeftClose, PanelLeftOpen, Search, Sun } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../../lib/api";
import { routingText } from "../../lib/reasons";
import { usePoll } from "../../lib/usePoll";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { WorkerChip } from "../WorkerStatus";

interface Props {
  collapsed: boolean;
  onToggleSidebar: () => void;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  onOpenPalette: () => void;
  onSignOut: () => void;
}

function ProviderChip() {
  const { data, error } = usePoll(api.status, 20_000);
  if (error) return <Badge tone="bad">Provider: unknown</Badge>;
  if (!data) return <Badge>Provider: checking…</Badge>;
  return (
    <Badge tone={data.is_model ? "ok" : "warn"} title={routingText(data.reason)}>
      {data.is_model ? `Model: ${data.provider}` : "No model (degraded)"}
    </Badge>
  );
}

/** Two steps so a stray click cannot stop everything; the confirm state times out on its own. */
function EmergencyStop() {
  const [armed, setArmed] = useState(false);
  const [message, setMessage] = useState("");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const press = async () => {
    if (!armed) {
      setArmed(true);
      timer.current = window.setTimeout(() => setArmed(false), 4000);
      return;
    }
    window.clearTimeout(timer.current);
    setArmed(false);
    try {
      const { stopped } = await api.stopAll();
      setMessage(`Stopped ${stopped} run${stopped === 1 ? "" : "s"}`);
    } catch {
      setMessage("Stop failed");
    }
    timer.current = window.setTimeout(() => setMessage(""), 5000);
  };

  return (
    <div className="flex items-center gap-2">
      <Button
        variant={armed ? "danger" : "secondary"}
        size="sm"
        className={armed ? undefined : "border-bad bg-transparent text-bad"}
        onClick={() => void press()}
      >
        <OctagonX aria-hidden="true" className="h-4 w-4" />
        {armed ? "Confirm: stop all runs" : "Emergency stop"}
      </Button>
      <span role="status" aria-live="polite" className="text-xs text-muted">
        {message}
      </span>
    </div>
  );
}

export function TopBar({
  collapsed,
  onToggleSidebar,
  theme,
  onToggleTheme,
  onOpenPalette,
  onSignOut,
}: Props) {
  return (
    <header className="flex flex-wrap items-center gap-3 border-b border-border/70 bg-bg/50 px-4 py-2 backdrop-blur-md">
      <Button
        variant="ghost"
        size="icon"
        onClick={onToggleSidebar}
        aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
      >
        {collapsed ? (
          <PanelLeftOpen aria-hidden="true" className="h-4 w-4" />
        ) : (
          <PanelLeftClose aria-hidden="true" className="h-4 w-4" />
        )}
      </Button>
      <span className="flex items-center gap-2 font-display text-lg font-semibold tracking-[0.2em]">
        <span aria-hidden="true" className="live-dot text-accent" />
        SIVART
      </span>
      <Button variant="secondary" size="sm" onClick={onOpenPalette} className="min-w-40 justify-start">
        <Search aria-hidden="true" className="h-4 w-4" />
        <span>Search or jump to…</span>
        <kbd className="ml-auto text-xs text-muted">Ctrl K</kbd>
      </Button>
      <div className="ml-auto flex flex-wrap items-center gap-3">
        <ProviderChip />
        <WorkerChip />
        <EmergencyStop />
        <Button
          variant="ghost"
          size="icon"
          onClick={onToggleTheme}
          aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
        >
          {theme === "dark" ? (
            <Sun aria-hidden="true" className="h-4 w-4" />
          ) : (
            <Moon aria-hidden="true" className="h-4 w-4" />
          )}
        </Button>
        <Button variant="ghost" size="sm" onClick={onSignOut}>
          <LogOut aria-hidden="true" className="h-4 w-4" />
          Sign out
        </Button>
      </div>
    </header>
  );
}
