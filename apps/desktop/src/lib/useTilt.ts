import { useCallback, useEffect, useRef, type PointerEvent } from "react";

export interface Tilt {
  /** Degrees about the horizontal axis (positive tips the top away). */
  rx: number;
  /** Degrees about the vertical axis. */
  ry: number;
  /** Pointer position inside the box, 0 to 100, for the highlight. */
  mx: number;
  my: number;
}

/** Tilt for a pointer at (x, y) over `rect`, at most `max` degrees at the edges. Pure, so testable. */
export function tiltFor(x: number, y: number, rect: Pick<DOMRect, "left" | "top" | "width" | "height">, max: number): Tilt {
  if (rect.width <= 0 || rect.height <= 0) return { rx: 0, ry: 0, mx: 50, my: 50 };
  const clamp = (n: number) => Math.min(0.5, Math.max(-0.5, n));
  const px = clamp((x - rect.left) / rect.width - 0.5);
  const py = clamp((y - rect.top) / rect.height - 0.5);
  const round = (n: number) => Math.round(n * 100) / 100 + 0; // "+ 0" turns -0 into 0 (no "-0deg")
  return { rx: round(-py * 2 * max), ry: round(px * 2 * max), mx: round((px + 0.5) * 100), my: round((py + 0.5) * 100) };
}

const prefersReducedMotion = (): boolean =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;

const VARS = ["--rx", "--ry", "--mx", "--my"] as const;

/**
 * Pointer-driven 3D tilt. Attach `ref` and the two handlers to an element with the `tilt` class. It
 * writes four CSS variables once per animation frame (no React re-render) and does nothing when the
 * OS asks for reduced motion.
 */
export function useTilt<T extends HTMLElement>(max = 7) {
  const ref = useRef<T>(null);
  const frame = useRef(0);

  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  const onPointerMove = useCallback(
    (e: PointerEvent<T>) => {
      const el = ref.current;
      if (el === null || prefersReducedMotion()) return;
      const { clientX, clientY } = e;
      cancelAnimationFrame(frame.current);
      frame.current = requestAnimationFrame(() => {
        const t = tiltFor(clientX, clientY, el.getBoundingClientRect(), max);
        el.style.setProperty("--rx", `${t.rx}deg`);
        el.style.setProperty("--ry", `${t.ry}deg`);
        el.style.setProperty("--mx", `${t.mx}%`);
        el.style.setProperty("--my", `${t.my}%`);
        el.dataset.tilting = "1";
      });
    },
    [max],
  );

  const onPointerLeave = useCallback(() => {
    cancelAnimationFrame(frame.current);
    const el = ref.current;
    if (el === null) return;
    VARS.forEach((v) => el.style.removeProperty(v));
    delete el.dataset.tilting;
  }, []);

  return { ref, onPointerMove, onPointerLeave };
}
