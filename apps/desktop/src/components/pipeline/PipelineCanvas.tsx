import {
  Background,
  BackgroundVariant,
  BaseEdge,
  getBezierPath,
  ReactFlow,
  type EdgeProps,
  type EdgeTypes,
  type NodeTypes,
} from "@xyflow/react";
import { useThemeStore } from "../../store/useThemeStore";
import { usePipelineStore, type PipelineEdge } from "../../store/usePipelineStore";
import { AuditorNode, PlannerNode, ScannerNode, WorkerNode } from "./nodes";

const EDGE_COLOR: Record<string, string> = {
  scanner: "#06b6d4",
  planner: "#8b5cf6",
  worker: "#f59e0b",
};

/** Edge whose dashes crawl, and glow, while data flows out of its source node. */
export function StreamEdge(props: EdgeProps<PipelineEdge>) {
  const [path] = getBezierPath(props);
  const flowing = props.data?.flowing === true;
  const color = EDGE_COLOR[props.source] ?? "#52525b";
  // SMIL motion ignores CSS `animation: none`, so respect reduced motion here, in code.
  const packets = flowing && !prefersReducedMotion();
  return (
    <>
      <BaseEdge
        id={props.id}
        path={path}
        className={flowing ? "edge-stream" : undefined}
        style={{
          stroke: flowing ? color : "var(--c-line)",
          strokeWidth: 2.5,
          filter: flowing ? `drop-shadow(0 0 4px ${color})` : undefined,
        }}
      />
      {packets &&
        PACKET_OFFSETS.map((offset) => (
          <circle key={offset} r={3.4} fill={color} style={{ filter: `drop-shadow(0 0 6px ${color})` }} data-testid="edge-packet">
            <animateMotion dur="1.8s" begin={`${offset}s`} repeatCount="indefinite" path={path} />
          </circle>
        ))}
    </>
  );
}

const PACKET_OFFSETS = [0, 0.6, 1.2] as const;

const prefersReducedMotion = (): boolean =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;

// Declared once, outside render: React Flow warns when these objects change identity.
const nodeTypes: NodeTypes = {
  scanner: ScannerNode,
  planner: PlannerNode,
  worker: WorkerNode,
  auditor: AuditorNode,
};
const edgeTypes: EdgeTypes = { stream: StreamEdge };

export function PipelineCanvas() {
  const nodes = usePipelineStore((s) => s.nodes);
  const edges = usePipelineStore((s) => s.edges);
  const theme = useThemeStore((s) => s.theme);
  const idle = nodes.every((n) => n.data.status === "idle");
  return (
    <div className="relative h-full w-full" data-testid="pipeline-canvas">
      {idle && (
        <p className="pointer-events-none absolute inset-x-0 top-3 z-10 text-center text-xs text-zinc-400">
          No runs yet. Use Run in the top bar to start one.
        </p>
      )}
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        fitView
        fitViewOptions={{ padding: 0.12 }}
        proOptions={{ hideAttribution: true }}
        colorMode={theme === "light" ? "light" : "dark"}
      >
        <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="var(--c-line)" />
      </ReactFlow>
    </div>
  );
}
