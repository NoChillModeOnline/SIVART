import { Bot, CheckCircle2, CircleAlert, FileText, PanelRightClose } from "lucide-react";
import type { ReactNode } from "react";
import { reasonText } from "../../lib/reasons";
import type { RunEventView } from "../../lib/types";
import { useRunEvents, type Connection } from "../../lib/useRunEvents";
import { useFocus } from "../../state/focus";
import { cn } from "../../lib/utils";
import { Button } from "../ui/button";

const CONNECTION_TEXT: Record<Connection, string> = {
  idle: "No run selected",
  connecting: "Connecting…",
  live: "Live",
  reconnecting: "Reconnecting…",
  ended: "Run finished",
  lost: "Connection lost. Reload the run to retry.",
};

type Item =
  | { type: "system"; key: string; icon: ReactNode; text: string }
  | { type: "model"; key: string; text: string };

/** System events are facts recorded by the application. Model text is commentary, shown apart. */
export function toItems(events: RunEventView[]): Item[] {
  const items: Item[] = [];
  for (const event of events) {
    const key = String(event.seq);
    if (event.kind === "commentary") {
      const last = items[items.length - 1];
      const piece = String(event.payload["text"] ?? "");
      if (last?.type === "model") last.text += piece;
      else items.push({ type: "model", key, text: piece });
    } else if (event.kind === "status") {
      const status = String(event.payload["status"] ?? "");
      const extra = status === "routed" ? ` via ${String(event.payload["provider"] ?? "?")}` : "";
      items.push({
        type: "system",
        key,
        icon: <CheckCircle2 aria-hidden="true" className="h-4 w-4 text-ok" />,
        text: `Status: ${status}${extra}`,
      });
    } else if (event.kind === "error") {
      items.push({
        type: "system",
        key,
        icon: <CircleAlert aria-hidden="true" className="h-4 w-4 text-bad" />,
        text: reasonText(String(event.payload["reason"] ?? "")),
      });
    } else if (event.kind === "artifact") {
      const digest = String(event.payload["sha256"] ?? "").slice(0, 10);
      items.push({
        type: "system",
        key,
        icon: <FileText aria-hidden="true" className="h-4 w-4 text-accent" />,
        text: `Saved ${String(event.payload["relpath"] ?? "").split("/").pop()} (sha256 ${digest}…)`,
      });
    }
  }
  return items;
}

export function EventPanel({ onClose }: { onClose: () => void }) {
  const { runId } = useFocus();
  const { events, connection } = useRunEvents(runId);
  const items = toItems(events);
  const live = connection === "live" || connection === "connecting" || connection === "reconnecting";
  return (
    <aside
      aria-label="Run activity"
      className="flex min-h-0 w-full flex-col border-t border-border/70 bg-bg/40 backdrop-blur-md lg:w-80 lg:border-l lg:border-t-0"
    >
      <div className="flex items-center justify-between border-b border-border/70 px-4 py-2">
        <h2 className="text-sm">Run activity</h2>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close activity panel">
          <PanelRightClose aria-hidden="true" className="h-4 w-4" />
        </Button>
      </div>
      <p
        role="status"
        aria-live="polite"
        className={cn(
          "flex items-center gap-2 px-4 py-3 text-xs",
          connection === "live" ? "text-ok" : connection === "lost" ? "text-bad" : "text-muted",
        )}
      >
        {live && <span aria-hidden="true" className="live-dot" />}
        <span className="font-mono">{CONNECTION_TEXT[connection]}</span>
      </p>
      {runId === null && (
        <p className="px-4 text-sm text-muted">Open or start a run and its events appear here as they happen.</p>
      )}
      <div className="min-h-0 flex-1 overflow-auto pb-4 pl-6 pr-4 pt-1">
      <ol className="relative flex flex-col gap-3 border-l border-border/70 pl-5">
        {items.map((item) =>
          item.type === "system" ? (
            <li key={item.key} className="relative text-sm">
              <span className="absolute -left-[30px] top-0.5 rounded-full bg-bg p-0.5 shadow-[0_0_12px_-2px_var(--glow)]">
                {item.icon}
              </span>
              {item.text}
            </li>
          ) : (
            <li
              key={item.key}
              className="relative rounded-lg border border-dashed border-accent-2/50 bg-accent-2/10 p-3 text-sm"
            >
              <span className="absolute -left-[25px] top-3 h-2 w-2 rounded-full border border-accent-2 bg-bg" />
              <p className="mb-1 flex items-center gap-1 text-xs text-muted">
                <Bot aria-hidden="true" className="h-3 w-3" />
                Model commentary (not verified)
              </p>
              <p className="whitespace-pre-wrap italic">{item.text}</p>
            </li>
          ),
        )}
        {runId !== null && items.length === 0 && connection !== "lost" && (
          <li className="text-sm text-muted">Waiting for events…</li>
        )}
      </ol>
      </div>
    </aside>
  );
}
