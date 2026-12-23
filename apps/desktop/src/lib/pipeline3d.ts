import type { NodeStatus } from "./types";

/**
 * The maths behind the 3D pipeline scene, kept free of three.js so it can be tested: where the four
 * stages sit, how each status looks, and where a data packet is along an edge.
 */

export interface V3 {
  x: number;
  y: number;
  z: number;
}

/** Stage positions down a gently curving column, centred on the origin, nearest stage at the bottom. */
export function stagePositions(count = 4, spacing = 1.2): V3[] {
  return Array.from({ length: count }, (_, i) => ({
    x: Math.sin(i * 1.15) * 0.6,
    y: ((count - 1) / 2 - i) * spacing,
    z: Math.cos(i * 1.15) * 0.45 - 0.25,
  }));
}

export type Tone = "stage" | "fault" | "planner";

export interface Look {
  /** Which colour to use: the stage's own, crimson for a failure, violet while waiting on you. */
  tone: Tone;
  /** Core glow, 0 to 1. */
  emissive: number;
  /** Pulses per second, 0 for steady. */
  pulseHz: number;
  /** Pulse depth: how far scale swings either side of 1. */
  pulseAmp: number;
  /** Shell spin in radians per second. */
  spin: number;
  /** Overall opacity of the stage's shell and ring. */
  opacity: number;
}

const LOOKS: Record<NodeStatus, Look> = {
  idle: { tone: "stage", emissive: 0.08, pulseHz: 0, pulseAmp: 0, spin: 0.08, opacity: 0.28 },
  // Waiting for a worker: a slow, dim breath that says "alive but not working", unlike running.
  queued: { tone: "stage", emissive: 0.2, pulseHz: 0.3, pulseAmp: 0.03, spin: 0.08, opacity: 0.45 },
  // Not reported: as dim as idle, so it never looks like progress.
  not_reported: { tone: "stage", emissive: 0.05, pulseHz: 0, pulseAmp: 0, spin: 0.04, opacity: 0.22 },
  not_run: { tone: "stage", emissive: 0.05, pulseHz: 0, pulseAmp: 0, spin: 0.04, opacity: 0.22 },
  running: { tone: "stage", emissive: 0.9, pulseHz: 1.1, pulseAmp: 0.07, spin: 0.9, opacity: 0.9 },
  blocked_for_approval: { tone: "planner", emissive: 0.6, pulseHz: 0.5, pulseAmp: 0.05, spin: 0.15, opacity: 0.75 },
  completed: { tone: "stage", emissive: 0.5, pulseHz: 0, pulseAmp: 0, spin: 0.25, opacity: 0.7 },
  failed: { tone: "fault", emissive: 0.85, pulseHz: 2.2, pulseAmp: 0.06, spin: 0.02, opacity: 0.9 },
};

export const statusLook = (status: NodeStatus): Look => LOOKS[status];

/** Scale factor at time `t` seconds for a look: 1 when steady, swinging when pulsing. */
export const pulseScale = (look: Look, t: number): number =>
  look.pulseHz === 0 ? 1 : 1 + look.pulseAmp * Math.sin(t * look.pulseHz * Math.PI * 2);

/** Data flows along an edge only while the stage it leaves is running. */
export const edgeActive = (sourceStatus: NodeStatus): boolean => sourceStatus === "running";

export const lerp3 = (a: V3, b: V3, t: number): V3 => ({
  x: a.x + (b.x - a.x) * t,
  y: a.y + (b.y - a.y) * t,
  z: a.z + (b.z - a.z) * t,
});

/** Phase (0..1, wrapping) of packet `index` of `count` at time `t`, one trip every `period` seconds. */
export function packetPhase(t: number, index: number, count: number, period = 1.8): number {
  const p = (t / period + index / count) % 1;
  return p < 0 ? p + 1 : p;
}

/** Where a packet is on the edge a -> b. It eases in and out so it seems to leave and arrive. */
export function packetPosition(a: V3, b: V3, phase: number): V3 {
  const eased = phase * phase * (3 - 2 * phase);
  return lerp3(a, b, eased);
}
