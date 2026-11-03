/**
 * A depth field of stars flying toward the viewer. Pure maths, so it can be tested; the canvas
 * component only draws what these functions produce.
 */

export type Tint = "scanner" | "planner" | "worker" | "auditor" | "text";
export const TINTS: readonly Tint[] = ["scanner", "planner", "worker", "auditor", "text"];

export interface Star {
  /** Position across the field, -1 to 1. */
  x: number;
  y: number;
  /** Depth: 1 is far away, near 0 is about to pass the viewer. */
  z: number;
  tint: Tint;
}

export type Random = () => number;

const NEAR = 0.04;

function spawn(rand: Random, z: number): Star {
  // Mostly the neutral tint, with a sprinkle of the four stage colours.
  const r = rand();
  const tint: Tint = r < 0.55 ? "text" : (TINTS[Math.min(3, Math.floor(((r - 0.55) / 0.45) * 4))] ?? "text");
  return { x: rand() * 2 - 1, y: rand() * 2 - 1, z, tint };
}

export function makeStars(count: number, rand: Random = Math.random): Star[] {
  return Array.from({ length: count }, () => spawn(rand, NEAR + rand() * (1 - NEAR)));
}

/** Move every star toward the viewer by `speed` depth-units per second; respawn the ones that pass. */
export function stepStars(stars: Star[], dtSeconds: number, speed: number, rand: Random = Math.random): void {
  const dt = Math.min(dtSeconds, 0.1); // a stalled tab must not teleport the field
  for (let i = 0; i < stars.length; i++) {
    const s = stars[i];
    if (s === undefined) continue;
    s.z -= speed * dt;
    if (s.z <= NEAR) stars[i] = spawn(rand, 1);
  }
}

export interface Projected {
  x: number;
  y: number;
  radius: number;
  alpha: number;
}

/**
 * Perspective projection onto a `width` x `height` canvas. (px, py) in -1..1 is the pointer: nearer
 * stars shift more than far ones, which is what makes it read as depth.
 */
export function project(s: Star, width: number, height: number, px: number, py: number): Projected {
  const depth = 1 - s.z; // 0 far, ~1 near
  const spread = Math.max(width, height) * 0.5;
  return {
    x: width / 2 + (s.x / s.z) * spread * 0.35 + px * depth * 46,
    y: height / 2 + (s.y / s.z) * spread * 0.35 + py * depth * 34,
    radius: 0.4 + depth * 1.9,
    alpha: Math.max(0, Math.min(1, depth * 1.1)) * 0.85,
  };
}

/** True when a projected star is worth drawing (on the canvas, with some brightness). */
export const visible = (p: Projected, width: number, height: number): boolean =>
  p.alpha > 0.02 && p.x >= -4 && p.x <= width + 4 && p.y >= -4 && p.y <= height + 4;
