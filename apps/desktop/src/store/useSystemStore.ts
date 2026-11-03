import { create } from "zustand";
import type { SystemStatsEvent } from "../lib/types";

const HISTORY = 30;
const push = (list: number[], v: number): number[] => [...list, v].slice(-HISTORY);

interface SystemState {
  cpu: number;
  mem: number;
  memGb: number;
  net: number;
  fps: number | null;
  tps: number | null;
  cpuHistory: number[];
  memHistory: number[];
  netHistory: number[];
  pushStats: (e: SystemStatsEvent) => void;
  setFps: (fps: number) => void;
  setTps: (tps: number) => void;
}

export const useSystemStore = create<SystemState>((set) => ({
  cpu: 0,
  mem: 0,
  memGb: 0,
  net: 0,
  fps: null,
  tps: null,
  cpuHistory: [],
  memHistory: [],
  netHistory: [],
  pushStats: (e) =>
    set((s) => ({
      cpu: e.cpu_pct,
      mem: e.mem_pct,
      memGb: e.mem_used_gb,
      net: e.net_mbps,
      cpuHistory: push(s.cpuHistory, e.cpu_pct),
      memHistory: push(s.memHistory, e.mem_pct),
      netHistory: push(s.netHistory, e.net_mbps),
    })),
  setFps: (fps) => set({ fps }),
  setTps: (tps) => set({ tps }),
}));
