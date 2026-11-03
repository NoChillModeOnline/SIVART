import * as Tabs from "@radix-ui/react-tabs";
import { useEffect, useState } from "react";
import { Group, Panel, Separator } from "react-resizable-panels";
import { ArtifactCanvas } from "../components/center/ArtifactCanvas";
import { DiffView } from "../components/center/DiffView";
import { TerminalView } from "../components/center/TerminalView";
import { ApprovalModal } from "../components/hitl/ApprovalModal";
import { LeftPane } from "../components/left/LeftPane";
import { PipelineCanvas } from "../components/pipeline/PipelineCanvas";
import { RightPane } from "../components/right/RightPane";
import { createDoubleTap, haltAll } from "../lib/halt";
import { CommandPalette, type CenterTab } from "./CommandPalette";
import { TopBar } from "./TopBar";

const TABS: { id: CenterTab; label: string }[] = [
  { id: "artifacts", label: "GenUI / Artifacts" },
  { id: "diff", label: "Unified Diff" },
  { id: "terminal", label: "Live Terminal" },
  { id: "pipeline", label: "Pipeline" },
];

const DOUBLE_ESC_MS = 400;

export function Shell() {
  const [tab, setTab] = useState<CenterTab>("artifacts");
  const [paletteOpen, setPaletteOpen] = useState(false);

  useEffect(() => {
    const onEsc = createDoubleTap(DOUBLE_ESC_MS, () => void haltAll());
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((open) => !open);
      } else if (e.key === "Escape" && !e.repeat) {
        onEsc(e.timeStamp);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="flex h-full flex-col">
      <TopBar />
      <Group orientation="horizontal" className="min-h-0 flex-1">
        <Panel defaultSize="18%" minSize="12%" maxSize="35%">
          <LeftPane />
        </Panel>
        <Separator className="w-px bg-line transition-colors hover:bg-scanner data-[separator=active]:bg-scanner" />
        <Panel minSize="30%">
          <Tabs.Root value={tab} onValueChange={(v) => setTab(v as CenterTab)} className="flex h-full flex-col">
            <Tabs.List className="flex border-b border-line bg-pane" aria-label="Execution surface">
              {TABS.map((t) => (
                <Tabs.Trigger
                  key={t.id}
                  value={t.id}
                  className="border-b-2 border-transparent px-3 py-2 text-xs text-zinc-400 data-[state=active]:border-scanner data-[state=active]:text-zinc-100"
                >
                  {t.label}
                </Tabs.Trigger>
              ))}
            </Tabs.List>
            {/* forceMount keeps the terminal alive (and buffering) while another tab is showing. */}
            <Tabs.Content value="artifacts" className="min-h-0 flex-1"><ArtifactCanvas /></Tabs.Content>
            <Tabs.Content value="diff" className="min-h-0 flex-1"><DiffView /></Tabs.Content>
            <Tabs.Content
              value="terminal"
              forceMount
              hidden={tab !== "terminal"}
              className="min-h-0 flex-1 data-[state=inactive]:hidden"
            >
              <TerminalView />
            </Tabs.Content>
            <Tabs.Content value="pipeline" className="min-h-0 flex-1"><PipelineCanvas /></Tabs.Content>
          </Tabs.Root>
        </Panel>
        <Separator className="w-px bg-line transition-colors hover:bg-scanner data-[separator=active]:bg-scanner" />
        <Panel defaultSize="22%" minSize="14%" maxSize="38%">
          <RightPane />
        </Panel>
      </Group>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} onTab={setTab} />
      <ApprovalModal />
    </div>
  );
}
