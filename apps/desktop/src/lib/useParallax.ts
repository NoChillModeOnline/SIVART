import { useEffect } from "react";

/** Pointer position as -1..1 across the window (clamped). Pure, so it can be tested. */
export function unitFor(x: number, y: number, width: number, height: number): { px: number; py: number } {
  if (width <= 0 || height <= 0) return { px: 0, py: 0 };
  const clamp = (n: number) => Math.min(1, Math.max(-1, n));
  return { px: Math.round(clamp((x / width) * 2 - 1) * 1000) / 1000 + 0, py: Math.round(clamp((y / height) * 2 - 1) * 1000) / 1000 + 0 };
}

const reducedMotion = (): boolean => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;

/**
 * Publishes the pointer as --px and --py on the root element, once per animation frame, for the
 * backdrop (floor grid, grid texture, starfield) to shift against the panes. Idle when motion is reduced.
 */
export function useParallax(): void {
  useEffect(() => {
    if (reducedMotion()) return;
    const root = document.documentElement;
    let frame = 0;
    const onMove = (e: PointerEvent) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const { px, py } = unitFor(e.clientX, e.clientY, window.innerWidth, window.innerHeight);
        root.style.setProperty("--px", String(px));
        root.style.setProperty("--py", String(py));
      });
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      cancelAnimationFrame(frame);
      root.style.removeProperty("--px");
      root.style.removeProperty("--py");
    };
  }, []);
}
