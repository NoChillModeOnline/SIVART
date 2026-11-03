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
  return (
    <BaseEdge
      id={props.id}
      path={path}
      className={flowing ? "edge-stream" : undefined}
      style={{
        stroke: flowing ? color : "#3f3f46",
        strokeWidth: 2.5,
        filter: flowing ? `drop-shadow(0 0 4px ${color})` : undefined,
      }}
    />
  );
}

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
  return (
    <div className="h-full w-full" data-testid="pipeline-canvas">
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
        colorMode="dark"
      >
        <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#27272a" />
      </ReactFlow>
    </div>
  );
}
