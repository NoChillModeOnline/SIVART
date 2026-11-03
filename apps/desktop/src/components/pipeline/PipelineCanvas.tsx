import { BaseEdge, getBezierPath, ReactFlow, type EdgeProps, type EdgeTypes, type NodeTypes } from "@xyflow/react";
import { usePipelineStore, type PipelineEdge } from "../../store/usePipelineStore";
import { AuditorNode, PlannerNode, ScannerNode, WorkerNode } from "./nodes";

/** Edge whose dashes crawl while data is flowing out of its source node. */
export function StreamEdge(props: EdgeProps<PipelineEdge>) {
  const [path] = getBezierPath(props);
  const flowing = props.data?.flowing === true;
  return (
    <BaseEdge
      id={props.id}
      path={path}
      className={flowing ? "edge-stream" : undefined}
      style={{ stroke: flowing ? "#06b6d4" : "#27272a", strokeWidth: 2 }}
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
        proOptions={{ hideAttribution: true }}
        colorMode="dark"
      />
    </div>
  );
}
