import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { ChevronDown, OctagonX } from "lucide-react";
import { useState } from "react";
import { ConnectDialog } from "../components/ConnectDialog";
import { haltAll } from "../lib/halt";
import { isTauri } from "../lib/ipc";
import { useConnectionStore } from "../store/useConnectionStore";
import { AUTONOMY_LABEL, type Autonomy } from "../lib/types";
import { runningCount, useAgentStore } from "../store/useAgentStore";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";

export function TopBar() {
  const projectPath = useAgentStore((s) => s.projectPath);
  const autonomy = useAgentStore((s) => s.autonomy);
  const setAutonomy = useAgentStore((s) => s.setAutonomy);
  const latency = useAgentStore((s) => s.latencyMs);
  const workers = useAgentStore(runningCount);
  const used = useAgentStore((s) => s.tokensUsed);
  const total = useAgentStore((s) => s.tokensTotal);
  const halted = useAgentStore((s) => s.halted);
  const resume = useAgentStore((s) => s.resume);
  const [haltFailed, setHaltFailed] = useState(false);
  const connection = useConnectionStore((s) => s.status);
  // Native app starts disconnected, so ask for the token straight away.
  const [connectOpen, setConnectOpen] = useState(isTauri());

  const halt = async () => setHaltFailed(!(await haltAll()));

  return (
    <header className="flex h-11 items-center gap-3 border-b border-line bg-pane px-3" role="banner">
      <span className="font-mono text-xs text-zinc-300" title="Active project" data-testid="project-path">
        {projectPath}
      </span>

      <Dropdown.Root>
        <Dropdown.Trigger asChild>
          <Button aria-label="Autonomy level">
            Autonomy: {AUTONOMY_LABEL[autonomy]} <ChevronDown size={13} />
          </Button>
        </Dropdown.Trigger>
        <Dropdown.Portal>
          <Dropdown.Content className="z-50 min-w-36 rounded-md border border-line bg-pane p-1 shadow-xl">
            <Dropdown.RadioGroup value={autonomy} onValueChange={(v) => setAutonomy(v as Autonomy)}>
              {(Object.keys(AUTONOMY_LABEL) as Autonomy[]).map((level) => (
                <Dropdown.RadioItem
                  key={level}
                  value={level}
                  className="cursor-pointer rounded px-2 py-1.5 text-xs outline-none data-[highlighted]:bg-zinc-800 data-[state=checked]:text-scanner"
                >
                  {AUTONOMY_LABEL[level]}
                </Dropdown.RadioItem>
              ))}
            </Dropdown.RadioGroup>
          </Dropdown.Content>
        </Dropdown.Portal>
      </Dropdown.Root>

      <div className="ml-auto flex items-center gap-2" aria-label="Telemetry">
        <Badge>{latency === null ? "– ms" : `${latency} ms`}</Badge>
        <Badge>{workers} workers</Badge>
        <Badge>
          {Math.round(used / 1000)}k / {Math.round(total / 1000)}k tok
        </Badge>
      </div>

      <Button
        variant={connection === "connected" ? "ghost" : "primary"}
        onClick={() => setConnectOpen(true)}
        aria-label="Connection"
      >
        {connection === "connected" ? "Connected" : connection === "connecting" ? "Connecting..." : "Connect"}
      </Button>
      <ConnectDialog open={connectOpen} onOpenChange={setConnectOpen} />

      {halted ? (
        <Button variant="ghost" onClick={resume}>
          Halted. Resume UI
        </Button>
      ) : null}
      <Button variant="danger" onClick={() => void halt()} aria-label="Emergency halt">
        <OctagonX size={14} /> Halt
      </Button>
      {haltFailed && (
        <span role="alert" className="text-xs text-fault">
          Backend unreachable: runs may still be going.
        </span>
      )}
    </header>
  );
}
