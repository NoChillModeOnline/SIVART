import { useEffect, useState } from "react";
import { Group, Panel, Separator } from "react-resizable-panels";
import { ConnectDialog } from "../components/ConnectDialog";
import { RunDialog } from "../components/RunDialog";
import { ArtifactCanvas } from "../components/center/ArtifactCanvas";
import { DiffView } from "../components/center/DiffView";
import { TerminalView } from "../components/center/TerminalView";
import { ApprovalModal } from "../components/hitl/ApprovalModal";
import { LeftPane } from "../components/left/LeftPane";
import { PipelineCanvas } from "../components/pipeline/PipelineCanvas";
import { RightPane } from "../components/right/RightPane";
import { Frame } from "../components/ui/frame";
import { createDoubleTap, haltAll } from "../lib/halt";
import { useConnectionStore } from "../store/useConnectionStore";
import { CommandPalette } from "./CommandPalette";
import { IconRail } from "./IconRail";
import { TopBar } from "./TopBar";

const DOUBLE_ESC_MS = 400;

// Thin gutters between cards; the whole 8px strip is the drag target.
const HGutter = () => <Separator className="w-2 rounded transition-colors hover:bg-scanner/40 data-[separator=active]:bg-scanner/60" />;
const VGutter = () => <Separator className="h-2 rounded transition-colors hover:bg-scanner/40 data-[separator=active]:bg-scanner/60" />;

export function Shell() {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [leftOpen, setLeftOpen] = useState(true);
  const connectOpen = useConnectionStore((s) => s.dialogOpen);
  const setConnectOpen = useConnectionStore((s) => s.setDialogOpen);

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
    <div className="flex h-full flex-col gap-2 p-2">
      <TopBar />
      <div className="flex min-h-0 flex-1 gap-1">
        <IconRail
          leftOpen={leftOpen}
          onToggleLeft={() => setLeftOpen((v) => !v)}
          onPalette={() => setPaletteOpen(true)}
          onConnect={() => setConnectOpen(true)}
        />
        <Group orientation="horizontal" className="min-h-0 flex-1">
          {leftOpen && (
            <>
              <Panel id="left" defaultSize="20%" minSize="14%" maxSize="32%">
                <LeftPane />
              </Panel>
              <HGutter />
            </>
          )}
          <Panel id="center" minSize="30%">
            <Group orientation="vertical">
              <Panel id="surface" defaultSize="66%" minSize="25%">
                <Group orientation="horizontal">
                  <Panel id="canvas" defaultSize="50%" minSize="20%">
                    <Frame title="Artifact canvas">
                      <ArtifactCanvas />
                    </Frame>
                  </Panel>
                  <HGutter />
                  <Panel id="diff" minSize="20%">
                    <Frame title="Monaco code diff">
                      <DiffView />
                    </Frame>
                  </Panel>
                </Group>
              </Panel>
              <VGutter />
              <Panel id="terminal" minSize="12%">
                <Frame title="Embedded terminal">
                  <TerminalView />
                </Frame>
              </Panel>
            </Group>
          </Panel>
          <HGutter />
          <Panel id="right" defaultSize="24%" minSize="16%" maxSize="40%">
            <Group orientation="vertical">
              <Panel id="dag" defaultSize="68%" minSize="25%">
                <Frame title="DAG pipeline">
                  <PipelineCanvas />
                </Frame>
              </Panel>
              <VGutter />
              <Panel id="agents" minSize="12%">
                <Frame title="Sub-agents and checkpoints">
                  <RightPane />
                </Frame>
              </Panel>
            </Group>
          </Panel>
        </Group>
      </div>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
      <ConnectDialog open={connectOpen} onOpenChange={setConnectOpen} />
      <RunDialog />
      <ApprovalModal />
    </div>
  );
}
