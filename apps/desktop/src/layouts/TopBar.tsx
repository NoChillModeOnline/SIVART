import { AlertTriangle, Copy, OctagonX, Play, ShieldAlert } from "lucide-react";
import { useApprovalStore } from "../store/useApprovalStore";
import { useState, type CSSProperties } from "react";
import { Button } from "../components/ui/button";
import { HoldButton } from "../components/ui/hold-button";
import { Logo } from "../components/ui/logo";
import { Sparkline } from "../components/ui/sparkline";
import { displayPath } from "../lib/project";
import { reasonText } from "../lib/reasons";
import { emergencyHalt, haltAll } from "../lib/halt";
import { AUTONOMY_LABEL, AUTONOMY_LEVELS } from "../lib/types";
import { useHudSampler } from "../lib/useHudSampler";
import { useTilt } from "../lib/useTilt";
import { cn } from "../lib/utils";
import { useAgentStore } from "../store/useAgentStore";
import { useConnectionStore } from "../store/useConnectionStore";
import { useSystemStore } from "../store/useSystemStore";
import { useRunsStore } from "../store/useRunsStore";
import { useToolStore } from "../store/useToolStore";
import { useUiStore } from "../store/useUiStore";


const LED_COLOUR = {
  connected: "var(--c-auditor)",
  connecting: "var(--c-scanner)",
  reconnecting: "var(--c-worker)",
  disconnected: "var(--c-fault)",
} as const;

function Stat({
  label,
  value,
  sub,
  tone,
  history,
  max,
}: {
  label: string;
  value: string;
  sub?: string;
  tone: string;
  history?: number[];
  max?: number;
}) {
  const tilt = useTilt<HTMLDivElement>(10);
  return (
    <div
      className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-md px-3 py-1"
      aria-label={label}
      ref={tilt.ref}
      onPointerMove={tilt.onPointerMove}
      onPointerLeave={tilt.onPointerLeave}
    >
      <div className="leading-tight">
        <div className="font-mono text-xs uppercase tracking-[0.1em] text-zinc-400">{label}</div>
        <div
          className="font-mono text-[13px] font-medium"
          style={{ color: tone, textShadow: `0 0 12px color-mix(in srgb, ${tone} 45%, transparent)` }}
        >
          {value}
        </div>
        {sub !== undefined && <div className="font-mono text-xs text-zinc-400">{sub}</div>}
      </div>
      {history !== undefined && (
        <span className="max-[1750px]:hidden">
          <Sparkline values={history} color={tone} max={max} />
        </span>
      )}
    </div>
  );
}

/** Live numbers. Its own component, with one selector per field, so a once-a-second sample re-renders
 *  only this and not the whole top bar. */
function Telemetry() {
  const cpu = useSystemStore((s) => s.cpu);
  const cpuHistory = useSystemStore((s) => s.cpuHistory);
  const mem = useSystemStore((s) => s.mem);
  const memGb = useSystemStore((s) => s.memGb);
  const memHistory = useSystemStore((s) => s.memHistory);
  const net = useSystemStore((s) => s.net);
  const netHistory = useSystemStore((s) => s.netHistory);
  const fps = useSystemStore((s) => s.fps);
  const tps = useSystemStore((s) => s.tps);
  const latency = useAgentStore((s) => s.latencyMs);
  // Hidden in a narrow window so the buttons on the right keep their room.
  return (
    <div className="ml-auto flex items-center divide-x divide-line/60 rounded-lg border border-line/70 bg-canvas/40 py-0.5 max-[1350px]:hidden" aria-label="Telemetry">
      <Stat label="CPU" value={`${cpu.toFixed(1)}%`} tone="var(--c-scanner)" history={cpuHistory} max={100} />
      <Stat label="MEM" value={`${mem.toFixed(1)}%`} sub={`${memGb.toFixed(1)} GB`} tone="var(--c-worker)" history={memHistory} max={100} />
      <Stat label="NET" value={`${net.toFixed(1)} Mb/s`} tone="var(--c-auditor)" history={netHistory} />
      <div className="flex items-center divide-x divide-line/60 border-l border-line/60 max-[1500px]:hidden">
        <Stat label="FPS" value={fps === null ? "–" : String(fps)} tone="var(--c-text)" />
        <Stat label="TPS" value={tps === null ? "–" : `${tps}`} tone="var(--c-text)" />
        <Stat label="API" value={latency === null ? "– ms" : `${latency} ms`} tone="var(--c-text)" />
      </div>
    </div>
  );
}

export function TopBar() {
  useHudSampler();
  const projectPath = useAgentStore((s) => s.projectPath);
  const autonomy = useAgentStore((s) => s.autonomy);
  const setAutonomy = useAgentStore((s) => s.setAutonomy);
  const halted = useAgentStore((s) => s.halted);
  const resume = useAgentStore((s) => s.resume);
  const connection = useConnectionStore((s) => s.status);
  const [haltFailed, setHaltFailed] = useState(false);
  const setConnectOpen = useConnectionStore((s) => s.setDialogOpen);
  const setRunOpen = useUiStore((s) => s.setRunDialogOpen);
  const setBottomTab = useUiStore((s) => s.setBottomTab);
  const failedCount = useRunsStore((s) => s.unseenFailed.length);
  const markSeen = useRunsStore((s) => s.markFailuresSeen);
  const pendingApprovals = useApprovalStore((s) => s.queue.length);
  const unavailable = useApprovalStore((s) => s.unavailable);
  const setApprovalOpen = useApprovalStore((s) => s.setModalOpen);
  const origin = useToolStore((s) => s.manifest?.origin ?? null);

  return (
    <header
      className="surface flex h-14 items-center gap-4 px-4"
      role="banner"
      data-pane="Top bar"
      tabIndex={-1}
    >
      <Logo />
      <span className="h-7 w-px shrink-0 bg-line" aria-hidden />
      <div className="min-w-[8rem] max-w-[22rem] shrink leading-tight">
        <div className="whitespace-nowrap font-mono text-xs uppercase tracking-[0.1em] text-zinc-400">Project context</div>
        <div className="truncate font-mono text-xs text-zinc-200" data-testid="project-path" title={displayPath(projectPath)}>
          {displayPath(projectPath) || "No project: set SIVART_APPROVED_ROOTS or start a run"}
        </div>
        {origin !== null && origin !== undefined && (
          <div className="flex items-center gap-1 font-mono text-xs text-zinc-400" data-testid="repo-origin">
            {/* Text, not an <a>: it is displayed and copyable, never navigated to. */}
            <span className="truncate" title={origin}>
              {origin.replace("https://", "")}
            </span>
            <button
              aria-label="Copy repository URL"
              title="Copy repository URL"
              className="rounded p-0.5 hover:bg-zinc-800 hover:text-zinc-100"
              onClick={() => void navigator.clipboard?.writeText(origin).catch(() => undefined)}
            >
              <Copy size={11} />
            </button>
          </div>
        )}
      </div>

      <div className="shrink-0 leading-tight">
        <div className="mb-0.5 flex items-baseline gap-1.5 whitespace-nowrap font-mono text-xs uppercase tracking-[0.1em] text-zinc-400">
          Autonomy level
          <span className="font-sans text-[10px] normal-case tracking-normal text-zinc-500">(UI only, not enforced)</span>
        </div>
        <div
          role="radiogroup"
          title="UI preference only: the API does not see or enforce this. Every action still needs your approval." aria-label="Autonomy level" className="flex rounded-md border border-line bg-canvas p-0.5">
          {AUTONOMY_LEVELS.map((level) => (
            <button
              key={level}
              role="radio"
              aria-checked={autonomy === level}
              onClick={() => setAutonomy(level)}
              className={cn(
                "whitespace-nowrap rounded px-3 py-0.5 text-xs transition-colors",
                autonomy === level
                  ? "bg-planner text-white shadow-[0_0_14px_-3px_var(--c-planner)]"
                  : "text-zinc-400 hover:text-zinc-100",
              )}
            >
              {AUTONOMY_LABEL[level]}
            </button>
          ))}
        </div>
      </div>

      {/* Hidden in a narrow window so the buttons on the right keep their room. */}
      <Telemetry />

      <div className="ml-auto flex shrink-0 items-center gap-2 min-[1351px]:ml-0">
        {halted && (
          <Button variant="ghost" onClick={resume}>
            Halted. Resume UI
          </Button>
        )}
        {unavailable !== null && (
          <span role="alert" className="text-xs text-fault" data-testid="approvals-unavailable">
            Approvals unavailable ({reasonText(unavailable)})
          </span>
        )}
        {pendingApprovals > 0 && (
          <Button
            variant="ghost"
            className="border-planner/60 text-planner"
            onClick={() => setApprovalOpen(true)}
            aria-label={`${pendingApprovals} approvals pending, open`}
          >
            <ShieldAlert size={13} /> {pendingApprovals} pending
          </Button>
        )}
        {failedCount > 0 && (
          <Button
            variant="danger"
            onClick={() => {
              setBottomTab("runs");
              markSeen();
            }}
            aria-label={`${failedCount} failed runs, open Runs`}
          >
            <AlertTriangle size={13} /> {failedCount} failed
          </Button>
        )}
        <Button variant="primary" onClick={() => setRunOpen(true)} aria-label="Start a run">
          <Play size={13} /> Run
        </Button>
        <Button
          variant={connection === "connected" ? "ghost" : "primary"}
          className={connection === "reconnecting" ? "border-worker/60 text-worker" : undefined}
          onClick={() => setConnectOpen(true)}
          aria-label="Connection"
        >
          <span
            className={cn("led", connection === "connected" && "led-live")}
            style={{ "--led": LED_COLOUR[connection] } as CSSProperties}
            aria-hidden
          />
          {{ connected: "Connected", connecting: "Connecting...", reconnecting: "Reconnecting...", disconnected: "Connect" }[connection]}
        </Button>
        {/* Stops sit apart from Run, so a stop is never one slip from a start. */}
        <div className="ml-2 flex items-center gap-2 border-l border-line pl-4" role="group" aria-label="Halt controls">
          <Button
            variant="ghost"
            className="border-fault/70 text-fault hover:text-fault"
            onClick={() => void haltAll().then((ok) => setHaltFailed(!ok))}
            aria-label="Halt all runs"
            title="Stop every running skill. The session stays connected."
          >
            <OctagonX size={14} /> Halt all runs
          </Button>
          <HoldButton
            label="Emergency halt: hold to activate"
            onActivate={() => void emergencyHalt().then((ok) => setHaltFailed(!ok))}
            className="inline-flex h-8 shrink-0 cursor-pointer items-center justify-center rounded-md border border-fault bg-fault px-3 text-xs font-medium text-white hover:bg-fault/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-scanner"
          >
            <AlertTriangle size={14} /> Hold to emergency halt
          </HoldButton>
        </div>
      </div>
      {haltFailed && (
        <span role="alert" className="absolute right-4 top-full z-50 mt-1 whitespace-nowrap rounded-md border border-fault bg-pane px-2 py-1 text-xs text-fault">
          Backend unreachable: runs may still be going.
        </span>
      )}
    </header>
  );
}
