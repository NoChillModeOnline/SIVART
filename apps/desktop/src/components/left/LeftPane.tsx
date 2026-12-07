import * as Accordion from "@radix-ui/react-accordion";
import { ChevronDown, FileText, Folder } from "lucide-react";
import { useEffect } from "react";
import { ipc } from "../../lib/ipc";
import { cn } from "../../lib/utils";
import { useAgentStore } from "../../store/useAgentStore";
import { contextMessage, useToolStore } from "../../store/useToolStore";
import { Frame } from "../ui/frame";
import { ModelChooser } from "./ModelChooser";
import { ProjectSetup } from "./ProjectSetup";

const PINNED = ["CLAUDE.md", "ARCHITECTURE.md", "GEMINI.md"];

/** Radial gauge: a 270-degree arc, green to violet to crimson as the context fills. */
export function TokenGauge({ used, total }: { used: number; total: number }) {
  const pct = total === 0 ? 0 : Math.min(100, Math.round((used / total) * 100));
  const R = 52;
  const C = 2 * Math.PI * R;
  const arc = C * 0.75;
  const filled = arc * (pct / 100);
  const k = (n: number) => `${Math.round(n / 1000)}k`;
  return (
    <div data-testid="saturation" className="flex flex-col items-center gap-3 p-3">
      <div
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Context memory saturation"
        className="relative h-36 w-36"
      >
        <svg viewBox="0 0 120 120" className="h-full w-full -rotate-[225deg]">
          <defs>
            <linearGradient id="gauge" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stopColor="var(--c-fault)" />
              <stop offset="50%" stopColor="var(--c-planner)" />
              <stop offset="100%" stopColor="var(--c-auditor)" />
            </linearGradient>
          </defs>
          <circle cx="60" cy="60" r={R} fill="none" stroke="var(--c-line)" strokeWidth="9" strokeLinecap="round" strokeDasharray={`${arc} ${C}`} />
          <circle
            cx="60"
            cy="60"
            r={R}
            fill="none"
            stroke={pct > 85 ? "var(--c-fault)" : "url(#gauge)"}
            strokeWidth="9"
            strokeLinecap="round"
            strokeDasharray={`${filled} ${C}`}
            style={{
              transition: "stroke-dasharray 0.4s",
              filter: "drop-shadow(0 0 6px color-mix(in srgb, var(--c-planner) 70%, transparent))",
            }}
          />
        </svg>
        {/* A glossy, bevelled knob under the figure: highlight top-left, shade bottom, cast shadow. */}
        <span
          className="absolute inset-[19%] rounded-full"
          style={{
            background:
              "radial-gradient(circle at 30% 22%, rgb(255 255 255 / 0.16), transparent 55%), linear-gradient(180deg, var(--c-pane), var(--c-canvas))",
            boxShadow:
              "inset 0 2px 3px rgb(255 255 255 / 0.1), inset 0 -7px 12px rgb(0 0 0 / 0.5), 0 8px 16px -6px rgb(0 0 0 / 0.7)",
          }}
          aria-hidden
        />
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-3xl font-light">{pct}%</span>
          <span className="text-xs text-zinc-400">/ {k(total)} ctx</span>
        </div>
      </div>
      <dl className="w-full space-y-1 text-xs">
        <Legend color="var(--c-planner)" label="Tokens used" value={`${k(used)} ctx`} />
        <Legend color="var(--c-scanner)" label="Window" value={`${k(total)} ctx`} />
        <Legend color="var(--c-line)" label="Remaining" value={`${k(Math.max(0, total - used))} ctx`} />
      </dl>
    </div>
  );
}

const Legend = ({ color, label, value }: { color: string; label: string; value: string }) => (
  <div className="flex items-center justify-between">
    <dt className="flex items-center gap-2 text-zinc-400">
      <span className="h-2 w-2 rounded-full" style={{ background: color }} />
      {label}
    </dt>
    <dd className="font-mono">{value}</dd>
  </div>
);

export function LeftPane() {
  const projectPath = useAgentStore((s) => s.projectPath);
  const used = useAgentStore((s) => s.tokensUsed);
  const total = useAgentStore((s) => s.tokensTotal);
  const manifest = useToolStore((s) => s.manifest);
  const servers = useToolStore((s) => s.servers);
  const setManifest = useToolStore((s) => s.setManifest);
  const manifestError = useToolStore((s) => s.manifestError);

  useEffect(() => {
    let live = true;
    if (projectPath === "") {
      setManifest(null);
      return;
    }
    ipc
      .readProjectContext(projectPath)
      .then((m) => live && setManifest(m))
      .catch((err: unknown) => live && setManifest(null, typeof err === "string" ? err : "unknown"));
    return () => {
      live = false;
    };
  }, [projectPath, setManifest]);

  return (
    <div className="flex h-full min-h-0 flex-col gap-2" aria-label="Context and tools">
      <ProjectSetup />
      <ModelChooser />
      <Frame title="Pinned context files" accent="scanner" order={2} className="h-auto min-h-0 shrink" bodyClassName="overflow-auto p-3">
        <div className="mb-1 flex items-center gap-1.5 text-xs text-zinc-400">
          <Folder size={14} /> context
        </div>
        {manifestError !== null && (
          <p role="alert" className="mb-2 text-xs text-worker">
            {contextMessage(manifestError)}
          </p>
        )}
        {manifestError === null && projectPath === "" && (
          <p className="mb-2 text-xs text-zinc-400">No project selected.</p>
        )}
        <ul className="space-y-0.5 border-l border-line pl-3">
          {(manifest?.files.map((f) => f.name) ?? PINNED).map((name) => {
            const file = manifest?.files.find((f) => f.name === name);
            return (
              <li key={name} className="flex items-center justify-between rounded px-1.5 py-1 text-xs hover:bg-zinc-800">
                <span className="flex items-center gap-1.5">
                  <FileText size={13} className={file?.present ? "text-scanner" : "text-zinc-500"} />
                  <span className={file?.present ? "" : "text-zinc-400"}>{name}</span>
                </span>
                <span className="font-mono text-xs text-zinc-400">
                  {file?.present ? `~${file.est_tokens} tok` : manifest === null ? "–" : "not found"}
                </span>
              </li>
            );
          })}
        </ul>
      </Frame>

      <Frame title="MCP servers" accent="auditor" order={3} className="h-auto min-h-0 shrink" bodyClassName="overflow-auto p-3">
        {Object.keys(servers).length === 0 && <p className="text-xs text-zinc-400">No servers reported.</p>}
        <Accordion.Root type="multiple" className="space-y-0.5">
          {Object.values(servers).map((srv) => (
            <Accordion.Item key={srv.server} value={srv.server}>
              <Accordion.Header>
                <Accordion.Trigger className="group flex w-full items-center justify-between rounded px-1.5 py-1 text-xs hover:bg-zinc-800">
                  <span className="flex items-center gap-2">
                    <span
                      className={cn("h-2 w-2 rounded-full", srv.connected ? "bg-auditor shadow-[0_0_6px_var(--c-auditor)]" : "bg-fault")}
                      aria-hidden
                    />
                    {srv.server}:{" "}
                    <span className={srv.connected ? "text-auditor" : "text-fault"}>
                      {srv.connected ? "connected" : "down"}
                    </span>
                  </span>
                  <ChevronDown size={13} className="transition-transform group-data-[state=open]:rotate-180" />
                </Accordion.Trigger>
              </Accordion.Header>
              <Accordion.Content className="ml-4 border-l border-line pl-2 text-xs">
                {srv.tools.length === 0 && <span className="text-zinc-400">No tools.</span>}
                {srv.tools.map((t) => (
                  <details key={t.name} className="mb-1">
                    <summary className="cursor-pointer font-mono">{t.name}</summary>
                    <p className="my-1 text-zinc-400">{t.description}</p>
                    <pre className="overflow-auto rounded bg-canvas p-1 font-mono text-xs">
                      {JSON.stringify(t.schema, null, 2)}
                    </pre>
                  </details>
                ))}
              </Accordion.Content>
            </Accordion.Item>
          ))}
        </Accordion.Root>
      </Frame>

      <Frame title="Token memory gauge" accent="planner" order={4} className="mt-auto h-auto shrink-0">
        <TokenGauge used={used} total={total} />
      </Frame>
    </div>
  );
}
