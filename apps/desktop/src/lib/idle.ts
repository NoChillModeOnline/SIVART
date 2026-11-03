import { useEffect } from "react";

/**
 * "Idle" means the window is hidden, or visible but without focus for a few seconds. Decorative
 * animation and the depth field stop while idle, so an app left open beside other work costs almost
 * nothing. Animation that carries meaning (pipeline pulses, packets) is not paused.
 */

export const IDLE_AFTER_MS = 4000;

let idle = false;
const listeners = new Set<(idle: boolean) => void>();

export const isIdle = (): boolean => idle;

export function onIdleChange(fn: (idle: boolean) => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function setIdle(next: boolean, root: HTMLElement = document.documentElement): void {
  if (next === idle) return;
  idle = next;
  if (next) root.dataset.idle = "1";
  else delete root.dataset.idle;
  listeners.forEach((fn) => fn(next));
}

/** Watch window focus and visibility. Mount once. */
export function useIdleWatcher(): void {
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const sleepSoon = () => {
      clearTimeout(timer);
      timer = setTimeout(() => setIdle(true), IDLE_AFTER_MS);
    };
    const wake = () => {
      clearTimeout(timer);
      setIdle(false);
    };
    const onVisibility = () => (document.hidden ? (clearTimeout(timer), setIdle(true)) : document.hasFocus() ? wake() : sleepSoon());

    if (document.hidden) setIdle(true);
    else if (!document.hasFocus()) sleepSoon();
    window.addEventListener("blur", sleepSoon);
    window.addEventListener("focus", wake);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("blur", sleepSoon);
      window.removeEventListener("focus", wake);
      document.removeEventListener("visibilitychange", onVisibility);
      setIdle(false);
    };
  }, []);
}
