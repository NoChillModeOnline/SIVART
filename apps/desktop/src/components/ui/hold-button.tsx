import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "../../lib/utils";

interface HoldButtonProps {
  /** Fires once, after the button has been held for `holdMs`, or after an assistive click is confirmed. */
  onActivate: () => void;
  holdMs?: number;
  label: string;
  className?: string;
  children: ReactNode;
}

/**
 * A button that acts only after being held, for an irreversible action. Works by primary-button
 * pointer and by holding Space or Enter. The fill shows progress; releasing, leaving, losing focus,
 * switching windows or hiding the page cancels.
 *
 * A click that did not come from a press on this button (a screen reader or voice control sends
 * one) cannot hold, so it opens an explicit confirm step instead.
 */
export function HoldButton({ onActivate, holdMs = 1200, label, className, children }: HoldButtonProps) {
  const [progress, setProgress] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const start = useRef(0);
  const raf = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pressed = useRef(false);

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

  // A release in another application never reaches this element, so a hold must end when the
  // window loses focus or the page is hidden.
  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === "hidden") cancel();
    };
    window.addEventListener("blur", cancel);
    document.addEventListener("visibilitychange", onHide);
    return () => {
      window.removeEventListener("blur", cancel);
      document.removeEventListener("visibilitychange", onHide);
    };
  }, [cancel]);

  const isActivateKey = (e: KeyboardEvent) => e.key === " " || e.key === "Enter";

  return (
    <>
      <button
        type="button"
        aria-label={label}
        title={`Hold for ${(holdMs / 1000).toFixed(1)} seconds. Releasing early cancels.`}
        className={cn("relative overflow-hidden", className)}
        onPointerDown={(e) => {
          if (e.button !== 0) return; // primary button only
          pressed.current = true;
          begin();
        }}
        onPointerUp={cancel}
        onPointerLeave={() => {
          pressed.current = false; // no click follows a press that left the button
          cancel();
        }}
        onPointerCancel={() => {
          pressed.current = false;
          cancel();
        }}
        onBlur={cancel}
        onClick={() => {
          // A click after a real press is the tail of a hold attempt. One with no press is assistive.
          if (pressed.current) {
            pressed.current = false;
            return;
          }
          setConfirming(true);
        }}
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
      {confirming && (
        <span role="group" aria-label="Confirm emergency action" className="inline-flex items-center gap-2">
          <button
            type="button"
            autoFocus
            className={cn("relative", className)}
            onClick={() => {
              setConfirming(false);
              onActivate();
            }}
          >
            Confirm
          </button>
          <button
            type="button"
            className="h-8 rounded-md border border-line px-3 text-xs text-zinc-300 hover:text-zinc-100"
            onClick={() => setConfirming(false)}
          >
            Cancel
          </button>
        </span>
      )}
    </>
  );
}
