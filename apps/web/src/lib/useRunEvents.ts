import { useEffect, useState } from "react";
import type { EventKind, RunEventView } from "./types";

export type Connection = "idle" | "connecting" | "live" | "reconnecting" | "ended" | "lost";

const KINDS: EventKind[] = ["status", "commentary", "artifact", "usage", "error"];

/** Add an event unless its sequence number is already present; keep the list ordered. */
export function mergeEvent(events: RunEventView[], incoming: RunEventView): RunEventView[] {
  if (events.some((e) => e.seq === incoming.seq)) return events;
  return [...events, incoming].sort((a, b) => a.seq - b.seq);
}

/**
 * Live events for one run over SSE. The browser reconnects by itself and resends Last-Event-ID,
 * so the server resumes after the last event seen; merging by `seq` makes a replay harmless.
 */
export function useRunEvents(runId: string | null): {
  events: RunEventView[];
  connection: Connection;
} {
  const [events, setEvents] = useState<RunEventView[]>([]);
  const [connection, setConnection] = useState<Connection>("idle");

  useEffect(() => {
    setEvents([]);
    if (runId === null) {
      setConnection("idle");
      return;
    }
    setConnection("connecting");
    const source = new EventSource(`/runs/${runId}/events`);
    const onEvent = (message: MessageEvent<string>) => {
      try {
        const parsed = JSON.parse(message.data) as RunEventView;
        setEvents((current) => mergeEvent(current, parsed));
        setConnection("live");
      } catch {
        // a malformed frame is dropped; the stream continues
      }
    };
    for (const kind of KINDS) source.addEventListener(kind, onEvent as EventListener);
    source.addEventListener("end", () => {
      source.close();
      setConnection("ended");
    });
    source.onopen = () => setConnection("live");
    source.onerror = () =>
      // CLOSED means the browser gave up (for example a 401); CONNECTING means it will retry.
      setConnection(source.readyState === EventSource.CLOSED ? "lost" : "reconnecting");
    return () => source.close();
  }, [runId]);

  return { events, connection };
}
