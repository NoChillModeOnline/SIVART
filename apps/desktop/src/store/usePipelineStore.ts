import type { Edge, Node } from "@xyflow/react";
import { create } from "zustand";
import type { NodeStatus, Stage } from "../lib/types";

export type ScannerData = {
  status: NodeStatus;
  note: string | null; model: string | null;
  files: number;
  dependencies: number;
  contextBytes: number;
};
export type PlannerData = {
  status: NodeStatus;
  note: string | null; model: string | null;
  steps: string[];
  permissions: string[];
  tools: string[];
};
export type WorkerThread = { id: string; label: string; progress: number };
export type WorkerData = { status: NodeStatus; note: string | null; model: string | null; threads: WorkerThread[] };
export type AuditorData = {
  status: NodeStatus;
  note: string | null; model: string | null;
  tests: { passed: number; failed: number };
  lint: "pending" | "pass" | "fail";
  assertions: number;
};

export type ScannerNodeT = Node<ScannerData, "scanner">;
export type PlannerNodeT = Node<PlannerData, "planner">;
export type WorkerNodeT = Node<WorkerData, "worker">;
export type AuditorNodeT = Node<AuditorData, "auditor">;
export type PipelineNode = ScannerNodeT | PlannerNodeT | WorkerNodeT | AuditorNodeT;

export type StreamEdgeData = { flowing: boolean };
export type PipelineEdge = Edge<StreamEdgeData, "stream">;

const NODE_FOR_STAGE: Record<Stage, PipelineNode["type"]> = {
  SCANNER: "scanner",
  PLANNER: "planner",
  WORKER: "worker",
  AUDITOR: "auditor",
};

export function initialNodes(): PipelineNode[] {
  return [
    {
      id: "scanner",
      type: "scanner",
      position: { x: 0, y: 0 },
      data: { status: "idle", note: null, model: null, files: 0, dependencies: 0, contextBytes: 0 },
    },
    {
      id: "planner",
      type: "planner",
      position: { x: 0, y: 160 },
      data: { status: "idle", note: null, model: null, steps: [], permissions: [], tools: [] },
    },
    {
      id: "worker",
      type: "worker",
      position: { x: 0, y: 320 },
      data: { status: "idle", note: null, model: null, threads: [] },
    },
    {
      id: "auditor",
      type: "auditor",
      position: { x: 0, y: 480 },
      data: { status: "idle", note: null, model: null, tests: { passed: 0, failed: 0 }, lint: "pending", assertions: 0 },
    },
  ];
}

export function initialEdges(): PipelineEdge[] {
  const ids = ["scanner", "planner", "worker", "auditor"];
  return ids.slice(0, -1).map((source, i) => ({
    id: `${source}->${ids[i + 1]}`,
    source,
    target: ids[i + 1] as string,
    type: "stream",
    data: { flowing: false },
  }));
}

interface PipelineState {
  nodes: PipelineNode[];
  edges: PipelineEdge[];
  setStatus: (stage: Stage, status: NodeStatus) => void;
  patchNode: (stage: Stage, patch: Partial<PipelineNode["data"]>) => void;
  reset: () => void;
}

// shortcut: the two `as PipelineNode` casts below. Spreading a per-stage patch into a node picked by
// `type` is sound at runtime (NODE_FOR_STAGE maps each stage to its own node type), but TypeScript
// cannot relate a Partial of the data union to the matching union member. Upgrade to a per-stage
// generic updater if more stages or fields are added.
export const usePipelineStore = create<PipelineState>((set) => ({
  nodes: initialNodes(),
  edges: initialEdges(),

  setStatus: (stage, status) =>
    set((s) => {
      const nodes = s.nodes.map((n) =>
        n.type === NODE_FOR_STAGE[stage] ? ({ ...n, data: { ...n.data, status } } as PipelineNode) : n,
      );
      const stateOf = (id: string): NodeStatus => nodes.find((n) => n.id === id)?.data.status ?? "idle";
      // An edge streams while its source is running: data is leaving that node.
      const edges = s.edges.map((e) => ({ ...e, data: { flowing: stateOf(e.source) === "running" } }));
      return { nodes, edges };
    }),

  patchNode: (stage, patch) =>
    set((s) => ({
      nodes: s.nodes.map((n) =>
        n.type === NODE_FOR_STAGE[stage] ? ({ ...n, data: { ...n.data, ...patch } } as PipelineNode) : n,
      ),
    })),

  reset: () => set({ nodes: initialNodes(), edges: initialEdges() }),
}));
