import { create } from "zustand";
import type { Autonomy, Stage } from "../lib/types";
import { STAGES } from "../lib/types";

export interface Checkpoint {
  id: number;
  stage: Stage;
  label: string;
  at: number;
  tokensUsed: number;
  costUsd: number;
}

export interface SubAgent {
  runId: string;
  task: string;
  startedAt: number;
  pid: number | null;
  progress: number; // 0..1
  status: "running" | "completed" | "failed";
}

interface AgentState {
  projectPath: string;
  autonomy: Autonomy;
  tokensUsed: number;
  tokensTotal: number;
  costUsd: number;
  burnRateUsdPerMin: number;
  latencyMs: number | null;
  stage: Stage;
  subAgents: Record<string, SubAgent>;
  checkpoints: Checkpoint[];
  halted: boolean;

  setProjectPath: (path: string) => void;
  setAutonomy: (level: Autonomy) => void;
  setLatency: (ms: number | null) => void;
  addUsage: (tokens: number, usd: number) => void;
  setStage: (stage: Stage) => void;
  upsertSubAgent: (agent: SubAgent) => void;
  pushCheckpoint: (label: string) => void;
  /** Drop every checkpoint after `id` and restore the counters and stage it recorded. */
  rewindTo: (id: number) => void;
  markHalted: () => void;
  resume: () => void;
}

/** Subagents the UI still counts as running. */
export const runningCount = (s: Pick<AgentState, "subAgents">): number =>
  Object.values(s.subAgents).filter((a) => a.status === "running").length;

const MAX_CHECKPOINTS = 50;
let nextCheckpoint = 1;

export const useAgentStore = create<AgentState>((set) => ({
  projectPath: "", // set from the first approved root at startup, or by starting a run
  autonomy: "manual",
  tokensUsed: 0,
  tokensTotal: 200_000,
  costUsd: 0,
  burnRateUsdPerMin: 0,
  latencyMs: null,
  stage: "SCANNER",
  subAgents: {},
  checkpoints: [],
  halted: false,

  setProjectPath: (projectPath) => set({ projectPath }),
  setAutonomy: (autonomy) => set({ autonomy }),
  setLatency: (latencyMs) => set({ latencyMs }),
  addUsage: (tokens, usd) =>
    set((s) => ({
      tokensUsed: Math.min(s.tokensTotal, s.tokensUsed + tokens),
      costUsd: s.costUsd + usd,
      burnRateUsdPerMin: usd * 60, // instantaneous: usd per second sample, scaled
    })),
  setStage: (stage) => set({ stage }),
  upsertSubAgent: (agent) => set((s) => ({ subAgents: { ...s.subAgents, [agent.runId]: agent } })),
  pushCheckpoint: (label) =>
    set((s) => {
      const cp: Checkpoint = {
        id: nextCheckpoint++,
        stage: s.stage,
        label,
        at: Date.now(),
        tokensUsed: s.tokensUsed,
        costUsd: s.costUsd,
      };
      return { checkpoints: [...s.checkpoints, cp].slice(-MAX_CHECKPOINTS) };
    }),
  rewindTo: (id) =>
    set((s) => {
      const index = s.checkpoints.findIndex((c) => c.id === id);
      const cp = s.checkpoints[index];
      if (cp === undefined) return s;
      return {
        checkpoints: s.checkpoints.slice(0, index + 1),
        stage: cp.stage,
        tokensUsed: cp.tokensUsed,
        costUsd: cp.costUsd,
      };
    }),
  markHalted: () =>
    set((s) => ({
      halted: true,
      subAgents: Object.fromEntries(
        Object.entries(s.subAgents).map(([k, a]) => [
          k,
          a.status === "running" ? { ...a, status: "failed" as const } : a,
        ]),
      ),
    })),
  resume: () => set({ halted: false }),
}));

/** Index of a stage in the fixed SCANNER -> PLANNER -> WORKER -> AUDITOR order. */
export const stageIndex = (stage: Stage): number => STAGES.indexOf(stage);
