import { AlertTriangle, Copy, OctagonX, Play, ShieldAlert } from "lucide-react";
import { useApprovalStore } from "../store/useApprovalStore";
import { useState } from "react";
import { Button } from "../components/ui/button";
import { Sparkline } from "../components/ui/sparkline";
import { emergencyHalt, haltAll } from "../lib/halt";
import { AUTONOMY_LABEL, type Autonomy } from "../lib/types";
import { useHudSampler } from "../lib/useHudSampler";
import { cn } from "../lib/utils";
import { useAgentStore } from "../store/useAgentStore";
import { useConnectionStore } from "../store/useConnectionStore";
import { useSystemStore } from "../store/useSystemStore";
import { useRunsStore } from "../store/useRunsStore";
import { useToolStore } from "../store/useToolStore";
import { useUiStore } from "../store/useUiStore";

const LEVELS = Object.keys(AUTONOMY_LABEL) as Autonomy[];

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
  return (
    <div className="flex shrink-0 items-center gap-2 whitespace-nowrap" aria-label={label}>
      <div className="leading-tight">
        <div className="text-[10px] uppercase text-zinc-400">{label}</div>
        <div className="font-mono text-xs" style={{ color: tone }}>
          {value}
        </div>
        {sub !== undefined && <div className="font-mono text-[10px] text-zinc-400">{sub}</div>}
      </div>
      {history !== undefined && (
        <span className="max-[1750px]:hidden">
          <Sparkline values={history} color={tone} max={max} />
        </span>
      )}
    </div>
  );
}

export function TopBar() {
  useHudSampler();
  const projectPath = useAgentStore((s) => s.projectPath);
  const autonomy = useAgentStore((s) => s.autonomy);
  const setAutonomy = useAgentStore((s) => s.setAutonomy);
  const latency = useAgentStore((s) => s.latencyMs);
  const halted = useAgentStore((s) => s.halted);
  const resume = useAgentStore((s) => s.resume);
  const connection = useConnectionStore((s) => s.status);
  const sys = useSystemStore();
  const [haltFailed, setHaltFailed] = useState(false);
  const setConnectOpen = useConnectionStore((s) => s.setDialogOpen);
  const setRunOpen = useUiStore((s) => s.setRunDialogOpen);
  const setBottomTab = useUiStore((s) => s.setBottomTab);
  const failedCount = useRunsStore((s) => s.unseenFailed.length);
  const markSeen = useRunsStore((s) => s.markFailuresSeen);
  const pendingApprovals = useApprovalStore((s) => s.queue.length);
  const setApprovalOpen = useApprovalStore((s) => s.setModalOpen);
  const origin = useToolStore((s) => s.manifest?.origin ?? null);

  return (
    <header
      className="flex h-14 items-center gap-5 rounded-lg border border-line bg-pane px-4"
      role="banner"
      data-pane="Top bar"
      tabIndex={-1}
    >
      <div className="min-w-0 leading-tight">
        <div className="text-[10px] uppercase tracking-wider text-zinc-400">Project context</div>
        <div className="truncate font-mono text-sm text-zinc-200" data-testid="project-path" title={projectPath}>
          {projectPath || "No project: set SIVART_APPROVED_ROOTS or start a run"}
        </div>
        {origin !== null && origin !== undefined && (
          <div className="flex items-center gap-1 font-mono text-[11px] text-zinc-400" data-testid="repo-origin">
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

      <div>
        <div className="mb-0.5 text-[10px] uppercase tracking-wider text-zinc-400">Autonomy level</div>
        <div role="radiogroup" aria-label="Autonomy level" className="flex rounded-md border border-line bg-canvas p-0.5">
          {LEVELS.map((level) => (
            <button
              key={level}
              role="radio"
              aria-checked={autonomy === level}
              onClick={() => setAutonomy(level)}
              className={cn(
                "whitespace-nowrap rounded px-3 py-0.5 text-xs transition-colors",
                autonomy === level ? "bg-planner text-white" : "text-zinc-400 hover:text-zinc-100",
              )}
            >
              {AUTONOMY_LABEL[level]}
            </button>
          ))}
        </div>
      </div>

      {/* Hidden in a narrow window so the buttons on the right keep their room. */}
      <div className="ml-auto flex items-center gap-5 max-[1350px]:hidden" aria-label="Telemetry">
        <Stat label="CPU" value={`${sys.cpu.toFixed(1)}%`} tone="#06b6d4" history={sys.cpuHistory} max={100} />
        <Stat
          label="MEM"
          value={`${sys.mem.toFixed(1)}%`}
          sub={`${sys.memGb.toFixed(1)} GB`}
          tone="#f59e0b"
          history={sys.memHistory}
          max={100}
        />
        <Stat label="NET" value={`${sys.net.toFixed(1)} Mb/s`} tone="#10b981" history={sys.netHistory} />
        <div className="flex items-center gap-5 max-[1500px]:hidden">
        <Stat label="FPS" value={sys.fps === null ? "–" : String(sys.fps)} tone="var(--c-text)" />
        <Stat label="TPS" value={sys.tps === null ? "–" : `${sys.tps}`} tone="var(--c-text)" />
        <Stat label="API" value={latency === null ? "– ms" : `${latency} ms`} tone="var(--c-text)" />
        </div>
      </div>

      <div className="ml-auto flex items-center gap-2 min-[1351px]:ml-0">
        {halted && (
          <Button variant="ghost" onClick={resume}>
            Halted. Resume UI
          </Button>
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
          {{ connected: "Connected", connecting: "Connecting...", reconnecting: "Reconnecting...", disconnected: "Connect" }[connection]}
        </Button>
        <Button variant="danger" onClick={() => void haltAll().then((ok) => setHaltFailed(!ok))} aria-label="Halt all">
          <OctagonX size={14} /> HALT ALL
        </Button>
        <Button
          variant="danger"
          className="bg-fault text-white hover:bg-fault/80"
          onClick={() => void emergencyHalt().then((ok) => setHaltFailed(!ok))}
          aria-label="Emergency halt"
        >
          <AlertTriangle size={14} /> EMERGENCY HALT
        </Button>
      </div>
      {haltFailed && (
        <span role="alert" className="text-xs text-fault">
          Backend unreachable: runs may still be going.
        </span>
      )}
    </header>
  );
}
