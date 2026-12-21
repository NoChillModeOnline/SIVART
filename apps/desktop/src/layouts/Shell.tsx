import { lazy, Suspense, useEffect, useState } from "react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { IntegrationsDialog } from "../components/IntegrationsDialog";
import { ShortcutsDialog } from "../components/ShortcutsDialog";
import { cyclePane, isTyping } from "../lib/panes";
import { useNarrow } from "../lib/useNarrow";
import { useParallax } from "../lib/useParallax";
import { usePerformance } from "../lib/usePerformance";
import { Backdrop } from "../components/ui/Backdrop";
import { PerformanceDialog } from "../components/PerformanceDialog";
import { ConnectDialog } from "../components/ConnectDialog";
import { ConnectionBanner } from "../components/ConnectionBanner";
import { RunDialog } from "../components/RunDialog";
import { CalendarView } from "../components/center/CalendarView";
import { WorkOrdersView } from "../components/center/WorkOrdersView";
import { RunsPanel } from "../components/center/RunsPanel";
import { Toaster } from "../components/ui/toaster";
import { cn } from "../lib/utils";
import { useUiStore } from "../store/useUiStore";
import { ArtifactCanvas } from "../components/center/ArtifactCanvas";
import { DiffView } from "../components/center/DiffView";
import { TerminalView } from "../components/center/TerminalView";
import { WorkspaceEmpty } from "../components/center/WorkspaceEmpty";
import { useApprovalStore } from "../store/useApprovalStore";
import { useArtifactStore } from "../store/useArtifactStore";
import { useRunsStore } from "../store/useRunsStore";
import { useTerminalStore } from "../store/useTerminalStore";
import { ApprovalModal } from "../components/hitl/ApprovalModal";
import { LeftPane } from "../components/left/LeftPane";
import { DagViewSwitch } from "../components/pipeline/DagViewSwitch";
import { WorkerBanner } from "../components/WorkerBanner";
import { PipelineCanvas } from "../components/pipeline/PipelineCanvas";
import { EmptyState } from "../components/ui/empty-state";
import { Box } from "lucide-react";
import { RightPane } from "../components/right/RightPane";
import { Badge } from "../components/ui/badge";
import { Frame } from "../components/ui/frame";
import { createDoubleTap, haltAll } from "../lib/halt";
import { useConnectionStore } from "../store/useConnectionStore";
import { CommandPalette } from "./CommandPalette";
import { IconRail } from "./IconRail";
import { TopBar } from "./TopBar";

const DOUBLE_ESC_MS = 400;

// three.js is large, so the 3D scene is its own chunk, fetched only when the 3D view is chosen.
const CodingAgentView = lazy(() => import("../components/center/CodingAgentView"));
const Pipeline3D = lazy(() => import("../components/pipeline/Pipeline3D"));

// Thin gutters between cards; the whole 8px strip is the drag target.
const HGutter = () => <Separator className="w-2 rounded transition-colors hover:bg-scanner/40 data-[separator=active]:bg-scanner/60" />;
const VGutter = () => <Separator className="h-2 rounded transition-colors hover:bg-scanner/40 data-[separator=active]:bg-scanner/60" />;

export function Shell() {
  const [paletteOpen, setPaletteOpen] = useState(false);
  useParallax();
  usePerformance();
  const narrow = useNarrow();
  const leftPref = useUiStore((s) => s.leftOpen);
  const toggleLeft = useUiStore((s) => s.toggleLeft);
  const setShortcutsOpen = useUiStore((s) => s.setShortcutsOpen);
  const dagView = useUiStore((s) => s.dagView);
  // A narrow window folds the context column away and hides the right column.
  const leftOpen = leftPref && !narrow;
  const showRight = !narrow;
  const rootIds = [leftOpen ? "left" : null, "center", showRight ? "right" : null].filter((x): x is string => x !== null);
  // Panel sizes are remembered per layout shape (which columns are showing).
  const root = useDefaultLayout({ id: `sivart-root-${rootIds.join("-")}`, panelIds: rootIds });
  const centerLayout = useDefaultLayout({ id: "sivart-center", panelIds: ["surface", "terminal"] });
  const surfaceLayout = useDefaultLayout({ id: "sivart-surface", panelIds: ["canvas", "diff"] });
  const rightLayout = useDefaultLayout({ id: "sivart-right", panelIds: ["dag", "agents"] });
  const bottomTab = useUiStore((s) => s.bottomTab);
  const [codingOpened, setCodingOpened] = useState(false);
  useEffect(() => {
    if (bottomTab === "coding") setCodingOpened(true);
  }, [bottomTab]);
  const setBottomTab = useUiStore((s) => s.setBottomTab);
  // Nothing to show: one workspace card stands in for the canvas, diff and terminal. They stay mounted
  // underneath (Monaco throws if it is unmounted while empty, and the terminal keeps buffering output).
  const noArtifacts = useArtifactStore((s) => s.payloads.length === 0);
  const noApprovals = useApprovalStore((s) => s.queue.length === 0);
  const noOutput = useTerminalStore((s) => s.runIds.length === 0);
  const noRuns = useRunsStore((s) => s.runs.length === 0);
  const idle = noArtifacts && noApprovals && noOutput && noRuns && bottomTab === "terminal";
  const calendarOpen = useUiStore((s) => s.calendarOpen);
  const workOrdersOpen = useUiStore((s) => s.workOrdersOpen);
  const overlay = calendarOpen || workOrdersOpen;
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
      } else if (e.key === "F6") {
        e.preventDefault();
        cyclePane(e.shiftKey ? -1 : 1);
      } else if (e.key === "?" && !isTyping(e.target) && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        setShortcutsOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setShortcutsOpen]);

  return (
    <div className="flex h-full flex-col gap-3 p-3">
      <Backdrop />
      <PerformanceDialog />
      <TopBar />
      <ConnectionBanner />
      <div className="flex min-h-0 flex-1 gap-1">
        <IconRail
          leftOpen={leftOpen}
          leftDisabled={narrow}
          onToggleLeft={toggleLeft}
          onPalette={() => setPaletteOpen(true)}
          onConnect={() => setConnectOpen(true)}
        />
        <Group
          orientation="horizontal"
          className="min-h-0 flex-1"
          id={`sivart-root-${rootIds.join("-")}`}
          defaultLayout={root.defaultLayout}
          onLayoutChanged={root.onLayoutChanged}
        >
          {leftOpen && (
            <>
              <Panel id="left" defaultSize="20%" minSize="14%" maxSize="32%">
                <LeftPane />
              </Panel>
              <HGutter />
            </>
          )}
          <Panel id="center" minSize="30%">
            <div className="relative h-full">
            {calendarOpen && (
              <div className="absolute inset-0 z-20">
                <Frame title="Calendar" accent="scanner" order={2}>
                  <CalendarView />
                </Frame>
              </div>
            )}
            {workOrdersOpen && (
              <div className="absolute inset-0 z-20">
                <Frame title="Work orders" accent="scanner" order={2}>
                  <WorkOrdersView />
                </Frame>
              </div>
            )}
            {idle && !overlay && (
              <div className="absolute inset-0 z-10">
                <Frame title="Workspace" accent="scanner" order={2}>
                  <WorkspaceEmpty />
                </Frame>
              </div>
            )}
            <div className={cn("h-full", (idle || overlay) && "invisible")} aria-hidden={idle || overlay}>
            <Group orientation="vertical" id="sivart-center" defaultLayout={centerLayout.defaultLayout} onLayoutChanged={centerLayout.onLayoutChanged}>
              <Panel id="surface" defaultSize="66%" minSize="25%">
                <Group orientation="horizontal" id="sivart-surface" defaultLayout={surfaceLayout.defaultLayout} onLayoutChanged={surfaceLayout.onLayoutChanged}>
                  <Panel id="canvas" defaultSize="50%" minSize="20%">
                    <Frame title="Artifact canvas" accent="planner" order={2}>
                      <ArtifactCanvas />
                    </Frame>
                  </Panel>
                  <HGutter />
                  <Panel id="diff" minSize="20%">
                    <Frame title="Monaco code diff" accent="worker" order={3}>
                      <DiffView />
                    </Frame>
                  </Panel>
                </Group>
              </Panel>
              <VGutter />
              <Panel id="terminal" minSize="12%">
                <Frame
                  title={{ terminal: "Embedded terminal", runs: "Runs", coding: "Coding Agents" }[bottomTab]}
                  accent="auditor"
                  order={4}
                  actions={
                    <div role="tablist" aria-label="Bottom pane" className="flex gap-1 text-xs">
                      {(["terminal", "runs", "coding"] as const).map((t) => (
                        <button
                          key={t}
                          role="tab"
                          aria-selected={bottomTab === t}
                          onClick={() => setBottomTab(t)}
                          className={cn(
                            "rounded px-2 py-0.5 capitalize",
                            bottomTab === t ? "bg-zinc-800 text-zinc-100" : "text-zinc-400 hover:text-zinc-100",
                          )}
                        >
                          {t === "coding" ? "Coding Agents" : t}
                        </button>
                      ))}
                    </div>
                  }
                >
                  {/* The terminal stays mounted (hidden) so output keeps buffering while Runs is open. */}
                  <div className={cn("h-full", bottomTab !== "terminal" && "hidden")}>
                    <TerminalView />
                  </div>
                  {bottomTab === "runs" && <RunsPanel />}
                  {(codingOpened || bottomTab === "coding") && (
                    <Suspense fallback={<p className="p-2 text-xs">Loading coding terminal…</p>}>
                      <CodingAgentView active={bottomTab === "coding"} />
                    </Suspense>
                  )}
                </Frame>
              </Panel>
            </Group>
            </div>
            </div>
          </Panel>
          {showRight && (
            <>
          <HGutter />
          <Panel id="right" defaultSize="24%" minSize="16%" maxSize="40%">
            <Group orientation="vertical" id="sivart-right" defaultLayout={rightLayout.defaultLayout} onLayoutChanged={rightLayout.onLayoutChanged}>
              <Panel id="dag" defaultSize="68%" minSize="25%">
                <Frame
                  title="DAG pipeline"
                  accent="scanner"
                  order={2}
                  actions={
                    <div className="flex items-center gap-2">
                      <DagViewSwitch />
                      <Badge title="Stages are inferred from one run's status (the selected run, else the newest). Skills do not report planning, so Planner shows not reported, and counts that are not reported show a dash.">
                        derived
                      </Badge>
                    </div>
                  }
                >
                  <div className="flex h-full flex-col">
                    <WorkerBanner />
                    <div className="min-h-0 flex-1">
                      {dagView === "3d" ? (
                        <Suspense fallback={<EmptyState icon={Box}>Loading the 3D view...</EmptyState>}>
                          <Pipeline3D />
                        </Suspense>
                      ) : (
                        <PipelineCanvas />
                      )}
                    </div>
                  </div>
                </Frame>
              </Panel>
              <VGutter />
              <Panel id="agents" minSize="12%">
                <Frame title="Sub-agents and checkpoints" accent="worker" order={5}>
                  <RightPane />
                </Frame>
              </Panel>
            </Group>
          </Panel>
            </>
          )}
        </Group>
      </div>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
      <ConnectDialog open={connectOpen} onOpenChange={setConnectOpen} />
      <RunDialog />
      <ShortcutsDialog />
      <IntegrationsDialog />
      <ApprovalModal />
      <Toaster />
    </div>
  );
}
