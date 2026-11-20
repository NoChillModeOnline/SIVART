import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "../../lib/utils";

interface HoldButtonProps {
  /** Fires once, after the button has been held for `holdMs`. Releasing early fires nothing. */
  onActivate: () => void;
  holdMs?: number;
  label: string;
  className?: string;
  children: ReactNode;
}

/**
 * A button that acts only after being held, for an irreversible action. Works by pointer and by
 * holding Space or Enter. The fill shows progress; releasing, leaving or losing focus cancels.
 */
export function HoldButton({ onActivate, holdMs = 1200, label, className, children }: HoldButtonProps) {
  const [progress, setProgress] = useState(0);
  const start = useRef(0);
  const raf = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const cancel = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
    cancelAnimationFrame(raf.current);
    setProgress(0);
  }, []);

  const begin = useCallback(() => {
    if (timer.current !== null) return;
    start.current = performance.now();
    const tick = () => {
      setProgress(Math.min(1, (performance.now() - start.current) / holdMs));
      raf.current = requestAnimationFrame(tick);
    };
    tick();
    timer.current = setTimeout(() => {
      cancel();
      onActivate();
    }, holdMs);
  }, [cancel, holdMs, onActivate]);

  useEffect(() => cancel, [cancel]);

  const isActivateKey = (e: KeyboardEvent) => e.key === " " || e.key === "Enter";

  return (
    <button
      type="button"
      aria-label={label}
      title={`Hold for ${(holdMs / 1000).toFixed(1)} seconds. Releasing early cancels.`}
      className={cn("relative overflow-hidden", className)}
      onPointerDown={begin}
      onPointerUp={cancel}
      onPointerLeave={cancel}
      onPointerCancel={cancel}
      onBlur={cancel}
      onKeyDown={(e) => {
        if (isActivateKey(e) && !e.repeat) {
          e.preventDefault();
          begin();
        }
      }}
      onKeyUp={(e) => {
        if (isActivateKey(e)) cancel();
      }}
    >
      <span
        aria-hidden
        className="pointer-events-none absolute inset-y-0 left-0 bg-black/30"
        style={{ width: `${progress * 100}%` }}
      />
      <span className="relative inline-flex items-center gap-1.5">{children}</span>
    </button>
  );
}
