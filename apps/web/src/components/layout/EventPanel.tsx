import { Bot, CheckCircle2, CircleAlert, FileText, PanelRightClose } from "lucide-react";
import type { ReactNode } from "react";
import { reasonText } from "../../lib/reasons";
import type { RunEventView } from "../../lib/types";
import { useRunEvents, type Connection } from "../../lib/useRunEvents";
import { useFocus } from "../../state/focus";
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
  return (
    <aside
      aria-label="Run activity"
      className="flex min-h-0 w-full flex-col border-t border-border bg-panel lg:w-80 lg:border-l lg:border-t-0"
    >
      <div className="flex items-center justify-between border-b border-border px-3 py-2">
        <h2 className="text-sm font-semibold">Run activity</h2>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close activity panel">
          <PanelRightClose aria-hidden="true" className="h-4 w-4" />
        </Button>
      </div>
      <p role="status" aria-live="polite" className="px-3 py-2 text-xs text-muted">
        {CONNECTION_TEXT[connection]}
      </p>
      <ol className="flex min-h-0 flex-1 flex-col gap-2 overflow-auto px-3 pb-3">
        {items.map((item) =>
          item.type === "system" ? (
            <li key={item.key} className="flex items-start gap-2">
              {item.icon}
              <span>{item.text}</span>
            </li>
          ) : (
            <li key={item.key} className="rounded-md border border-dashed border-border p-2">
              <p className="mb-1 flex items-center gap-1 text-xs text-muted">
                <Bot aria-hidden="true" className="h-3 w-3" />
                Model commentary (not verified)
              </p>
              <p className="whitespace-pre-wrap italic">{item.text}</p>
            </li>
          ),
        )}
        {runId !== null && items.length === 0 && connection !== "lost" && (
          <li className="text-muted">Waiting for events…</li>
        )}
      </ol>
    </aside>
  );
}
