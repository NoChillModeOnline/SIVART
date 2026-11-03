import { useEffect } from "react";
import { isIdle } from "./idle";
import { useAgentStore } from "../store/useAgentStore";
import { useSystemStore } from "../store/useSystemStore";

export const FPS_EVERY_MS = 5000;
export const FPS_WINDOW_MS = 1000;

/**
 * FPS can only be measured by counting animation frames, and a permanent frame loop wakes the main
 * thread 60 times a second and stops the app ever idling. So it counts for one second out of every
 * five, and not at all while the window is hidden or idle. TPS (tokens added per second) is a cheap
 * 1 s timer that only writes when the number changes.
 */
export function useHudSampler(): void {
  useEffect(() => {
    let raf = 0;
    let lastTokens = useAgentStore.getState().tokensUsed;

    const measure = () => {
      if (document.hidden || isIdle()) return; // nothing worth measuring; keep the last reading
      let frames = 0;
      let start = 0;
      const loop = (now: number) => {
        if (start === 0) start = now;
        frames += 1;
        if (now - start >= FPS_WINDOW_MS) {
          useSystemStore.getState().setFps(Math.round((frames * 1000) / (now - start)));
          return; // done: no loop is left running between samples
        }
        raf = requestAnimationFrame(loop);
      };
      raf = requestAnimationFrame(loop);
    };

    measure();
    const fpsTimer = setInterval(measure, FPS_EVERY_MS);
    const tpsTimer = setInterval(() => {
      const tokens = useAgentStore.getState().tokensUsed;
      const sys = useSystemStore.getState();
      const tps = Math.max(0, tokens - lastTokens);
      if (sys.tps !== tps) sys.setTps(tps);
      lastTokens = tokens;
    }, 1000);
    return () => {
      cancelAnimationFrame(raf);
      clearInterval(fpsTimer);
      clearInterval(tpsTimer);
    };
  }, []);
}
