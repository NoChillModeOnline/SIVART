import type { HTMLAttributes } from "react";
import type { RunStatus } from "../../lib/types";
import { cn } from "../../lib/utils";

type Tone = "neutral" | "accent" | "ok" | "warn" | "bad";

const TONES: Record<Tone, string> = {
  neutral: "border-border bg-transparent text-muted",
  accent: "border-accent text-accent",
  ok: "border-ok text-ok",
  warn: "border-warn text-warn",
  bad: "border-bad text-bad",
};

export function Badge({
  tone = "neutral",
  className,
  ...props
}: HTMLAttributes<HTMLSpanElement> & { tone?: Tone }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border bg-current/10 px-2.5 py-0.5 text-xs font-medium",
        TONES[tone],
        className,
      )}
      {...props}
    />
  );
}

const STATUS_TONE: Record<RunStatus, Tone> = {
  queued: "neutral",
  running: "accent",
  awaiting_approval: "warn",
  succeeded: "ok",
  failed: "bad",
  cancelling: "warn",
  cancelled: "neutral",
};

/** The status is always spelled out; colour only reinforces it. */
export function StatusBadge({ status }: { status: RunStatus }) {
  return <Badge tone={STATUS_TONE[status]}>{status.replace("_", " ")}</Badge>;
}
