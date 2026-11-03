import { useEffect, useRef } from "react";
import { subscribeParallax } from "../../lib/useParallax";

/**
 * The grid texture and the perspective floor behind the panes. They are real elements (not pseudo-
 * elements) so the pointer offset can be set as a variable on this small subtree only. The floor's
 * drift is a transform animation, which the GPU composites without repainting.
 */
export function Backdrop() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(
    () =>
      subscribeParallax((px, py) => {
        const el = ref.current;
        if (el === null) return;
        el.style.setProperty("--px", String(px));
        el.style.setProperty("--py", String(py));
      }),
    [],
  );
  return (
    <div ref={ref} aria-hidden className="backdrop">
      <div className="backdrop-grid" />
      <div className="backdrop-floor" />
    </div>
  );
}
