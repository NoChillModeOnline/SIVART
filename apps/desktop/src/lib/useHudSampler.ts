import { useEffect } from "react";
import { useAgentStore } from "../store/useAgentStore";
import { useSystemStore } from "../store/useSystemStore";

/** Measures real FPS (animation frames per second) and TPS (tokens added per second). */
export function useHudSampler(): void {
  useEffect(() => {
    let frames = 0;
    let raf = 0;
    let lastTokens = useAgentStore.getState().tokensUsed;
    const count = () => {
      frames += 1;
      raf = requestAnimationFrame(count);
    };
    raf = requestAnimationFrame(count);
    const timer = setInterval(() => {
      const tokens = useAgentStore.getState().tokensUsed;
      const sys = useSystemStore.getState();
      sys.setFps(frames);
      sys.setTps(Math.max(0, tokens - lastTokens));
      frames = 0;
      lastTokens = tokens;
    }, 1000);
    return () => {
      cancelAnimationFrame(raf);
      clearInterval(timer);
    };
  }, []);
}
