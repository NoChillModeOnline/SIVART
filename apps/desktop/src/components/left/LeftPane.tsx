import * as Accordion from "@radix-ui/react-accordion";
import { ChevronDown, FileText, Server } from "lucide-react";
import { useEffect } from "react";
import { ipc } from "../../lib/ipc";
import { cn } from "../../lib/utils";
import { useAgentStore } from "../../store/useAgentStore";
import { useToolStore } from "../../store/useToolStore";
import { Badge } from "../ui/badge";

const PINNED = ["CLAUDE.md", "ARCHITECTURE.md", "GEMINI.md"];

export function SaturationMeter({ used, total }: { used: number; total: number }) {
  const pct = total === 0 ? 0 : Math.min(100, Math.round((used / total) * 100));
  const tone = pct > 85 ? "bg-fault" : pct > 60 ? "bg-worker" : "bg-auditor";
  return (
    <div data-testid="saturation">
      <div className="mb-1 flex justify-between text-xs text-zinc-400">
        <span>Context memory</span>
        <span className="font-mono">{pct}%</span>
      </div>
      <div
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Context memory saturation"
        className="h-2 rounded bg-line"
      >
        <div className={cn("h-2 rounded", tone)} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export function LeftPane() {
  const projectPath = useAgentStore((s) => s.projectPath);
  const used = useAgentStore((s) => s.tokensUsed);
  const total = useAgentStore((s) => s.tokensTotal);
  const manifest = useToolStore((s) => s.manifest);
  const servers = useToolStore((s) => s.servers);
  const setManifest = useToolStore((s) => s.setManifest);

  useEffect(() => {
    let live = true;
    ipc
      .readProjectContext(projectPath)
      .then((m) => live && setManifest(m))
      .catch(() => live && setManifest(null));
    return () => {
      live = false;
    };
  }, [projectPath, setManifest]);

  return (
    <aside className="flex h-full flex-col gap-4 overflow-auto bg-pane p-3" aria-label="Context and tools">
      <section>
        <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-400">Pinned context</h2>
        <ul className="space-y-1">
          {PINNED.map((name) => {
            const file = manifest?.files.find((f) => f.name === name);
            return (
              <li key={name} className="flex items-center justify-between text-xs">
                <span className="flex items-center gap-1.5">
                  <FileText size={13} className={file?.present ? "text-scanner" : "text-zinc-600"} />
                  {name}
                </span>
                <span className="font-mono text-zinc-500">
                  {file?.present ? `~${file.est_tokens} tok` : "missing"}
                </span>
              </li>
            );
          })}
        </ul>
      </section>

      <section>
        <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-400">Tools / MCP</h2>
        {Object.keys(servers).length === 0 && <p className="text-xs text-zinc-500">No servers reported.</p>}
        <Accordion.Root type="multiple" className="space-y-1">
          {Object.values(servers).map((srv) => (
            <Accordion.Item key={srv.server} value={srv.server} className="rounded border border-line">
              <Accordion.Header>
                <Accordion.Trigger className="group flex w-full items-center justify-between p-2 text-xs">
                  <span className="flex items-center gap-1.5">
                    <Server size={13} />
                    {srv.server}
                  </span>
                  <span className="flex items-center gap-2">
                    <Badge className={srv.connected ? "text-auditor" : "text-fault"}>
                      {srv.connected ? "connected" : "down"}
                    </Badge>
                    <ChevronDown size={13} className="transition-transform group-data-[state=open]:rotate-180" />
                  </span>
                </Accordion.Trigger>
              </Accordion.Header>
              <Accordion.Content className="border-t border-line p-2 text-xs">
                {srv.tools.length === 0 && <span className="text-zinc-500">No tools.</span>}
                {srv.tools.map((t) => (
                  <details key={t.name} className="mb-1">
                    <summary className="cursor-pointer font-mono">{t.name}</summary>
                    <p className="my-1 text-zinc-400">{t.description}</p>
                    <pre className="overflow-auto rounded bg-canvas p-1 font-mono text-[11px]">
                      {JSON.stringify(t.schema, null, 2)}
                    </pre>
                  </details>
                ))}
              </Accordion.Content>
            </Accordion.Item>
          ))}
        </Accordion.Root>
      </section>

      <div className="mt-auto">
        <SaturationMeter used={used} total={total} />
      </div>
    </aside>
  );
}
