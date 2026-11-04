import { create } from "zustand";

/**
 * Performance settings and the one question every effect asks: "may I run?".
 *
 * Effects level: full runs everything; balanced drops the decorative depth effects (starfield, pointer
 * tilt, parallax) but keeps status animation; off is flat and still. The OS "reduce motion" setting
 * always wins. On battery, "full" quietly becomes "balanced" if the owner left that option on.
 */

export type Effects = "full" | "balanced" | "off";
export type GpuPreference = "high" | "default" | "low";
export const EFFECTS: readonly Effects[] = ["full", "balanced", "off"];
export const GPU_PREFS: readonly GpuPreference[] = ["high", "default", "low"];

export type Feature =
  | "starfield" // the depth field behind the panes
  | "parallax" // backdrop shifting with the pointer
  | "tilt" // pointer tilt on nodes and tiles
  | "backdrop" // the drifting floor grid and grid texture
  | "status" // animation that carries meaning: pulses, packets, the 3D scene loop
  | "entrance"; // the leaning pane entrance and other one-off flourishes

const ALLOWED: Record<Effects, readonly Feature[]> = {
  full: ["starfield", "parallax", "tilt", "backdrop", "status", "entrance"],
  balanced: ["status", "entrance", "backdrop"],
  off: [],
};

/** Full becomes balanced on battery when the owner allows it. */
export function effectiveEffects(effects: Effects, autoBattery: boolean, onBattery: boolean): Effects {
  return effects === "full" && autoBattery && onBattery ? "balanced" : effects;
}

export function allowed(feature: Feature, level: Effects, osReducedMotion: boolean): boolean {
  return !osReducedMotion && ALLOWED[level].includes(feature);
}

const KEY = "sivart.perf";

interface Saved {
  effects: Effects;
  gpu: GpuPreference;
  autoBattery: boolean;
}
const DEFAULTS: Saved = { effects: "balanced", gpu: "default", autoBattery: true };

function read(): Saved {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (typeof raw !== "object" || raw === null) return DEFAULTS;
    const r = raw as Record<string, unknown>;
    return {
      effects: EFFECTS.find((e) => e === r.effects) ?? DEFAULTS.effects,
      gpu: GPU_PREFS.find((g) => g === r.gpu) ?? DEFAULTS.gpu,
      autoBattery: typeof r.autoBattery === "boolean" ? r.autoBattery : DEFAULTS.autoBattery,
    };
  } catch {
    return DEFAULTS; // storage blocked or corrupt: defaults, just not remembered
  }
}

interface PerfState extends Saved {
  /** Whether the machine is running on battery (null until known or when the browser cannot say). */
  onBattery: boolean;
  setEffects: (effects: Effects) => void;
  setGpu: (gpu: GpuPreference) => void;
  setAutoBattery: (on: boolean) => void;
  setOnBattery: (on: boolean) => void;
  /** The Performance dialog (not remembered). */
  dialogOpen: boolean;
  setDialogOpen: (open: boolean) => void;
}

function save(s: Saved): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(s));
  } catch {
    // not remembered
  }
}

export const usePerfStore = create<PerfState>((set, get) => ({
  ...read(),
  onBattery: false,
  setEffects: (effects) => {
    set({ effects });
    save({ ...pick(get()), effects });
  },
  setGpu: (gpu) => {
    set({ gpu });
    save({ ...pick(get()), gpu });
  },
  setAutoBattery: (autoBattery) => {
    set({ autoBattery });
    save({ ...pick(get()), autoBattery });
  },
  setOnBattery: (onBattery) => set({ onBattery }),
  dialogOpen: false,
  setDialogOpen: (dialogOpen) => set({ dialogOpen }),
}));

const pick = (s: PerfState): Saved => ({ effects: s.effects, gpu: s.gpu, autoBattery: s.autoBattery });

/** The level actually in force right now. */
export function currentEffects(): Effects {
  const s = usePerfStore.getState();
  return effectiveEffects(s.effects, s.autoBattery, s.onBattery);
}

export const osReducedMotion = (): boolean =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;

/** May `feature` run right now? Read at the moment of use, so a settings change takes effect at once. */
export const may = (feature: Feature): boolean => allowed(feature, currentEffects(), osReducedMotion());

/** WebGL powerPreference for a saved GPU choice. */
export function powerPreference(gpu: GpuPreference): "high-performance" | "default" | "low-power" {
  return gpu === "high" ? "high-performance" : gpu === "low" ? "low-power" : "default";
}

/** 3D render cost per level: sharpness (pixel ratio cap) and the minimum ms between frames (0 = every frame). */
export function renderBudget(level: Effects): { maxPixelRatio: number; frameMs: number } {
  return level === "full" ? { maxPixelRatio: 2, frameMs: 0 } : { maxPixelRatio: 1, frameMs: 33 };
}

/** Mirror the effective level onto the root element so CSS can switch decorative layers off. */
export function applyEffects(root: HTMLElement = document.documentElement): void {
  root.dataset.fx = currentEffects();
}
