import { useEffect, useRef } from "react";
import { subscribeParallax } from "../../lib/useParallax";

/**
 * The fine grid behind the panes, the same grid as the web app's page background. It is a real element
 * so the pointer offset can be set as a variable on this small subtree only.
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
    <div ref={ref} aria-hidden className="backdrop" />
  );
}
