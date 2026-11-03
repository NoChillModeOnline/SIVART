import { useEffect } from "react";
import { may } from "./perf";

/** Pointer position as -1..1 across the window (clamped). Pure, so it can be tested. */
export function unitFor(x: number, y: number, width: number, height: number): { px: number; py: number } {
  if (width <= 0 || height <= 0) return { px: 0, py: 0 };
  const clamp = (n: number) => Math.min(1, Math.max(-1, n));
  const round = (n: number) => Math.round(clamp(n) * 1000) / 1000 + 0; // "+ 0" turns -0 into 0
  return { px: round((x / width) * 2 - 1), py: round((y / height) * 2 - 1) };
}

/**
 * The current pointer offset, shared by the backdrop and the starfield. It is plain module state,
 * not a CSS variable on the root: changing an inherited variable there would restyle the whole page
 * on every pointer move.
 */
export const parallax = { px: 0, py: 0 };

type Listener = (px: number, py: number) => void;
const listeners = new Set<Listener>();

export function subscribeParallax(fn: Listener): () => void {
  listeners.add(fn);
  fn(parallax.px, parallax.py);
  return () => listeners.delete(fn);
}

export function publishParallax(px: number, py: number): void {
  parallax.px = px;
  parallax.py = py;
  listeners.forEach((fn) => fn(px, py));
}

/** Track the pointer, once per animation frame, while the "parallax" effect is allowed. Mount once. */
export function useParallax(): void {
  useEffect(() => {
    let frame = 0;
    const onMove = (e: PointerEvent) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!may("parallax")) {
          if (parallax.px !== 0 || parallax.py !== 0) publishParallax(0, 0); // settle when switched off
          return;
        }
        const { px, py } = unitFor(e.clientX, e.clientY, window.innerWidth, window.innerHeight);
        publishParallax(px, py);
      });
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      cancelAnimationFrame(frame);
      publishParallax(0, 0);
    };
  }, []);
}
