import { useEffect, useRef } from "react";
import { isIdle, onIdleChange } from "../../lib/idle";
import { may, usePerfStore } from "../../lib/perf";
import { makeStars, project, stepStars, visible, type Tint } from "../../lib/starfield";
import { parallax } from "../../lib/useParallax";

const STAR_COUNT = 110;
const SPEED = 0.045; // depth units per second: a slow drift, not a warp
const FRAME_MS = 1000 / 30; // 30 fps is plenty for a backdrop

interface Palette {
  colours: Record<Tint, string>;
  glow: number;
}

/** Read the theme once (and again on a theme change), never per frame: style queries force a recalculation. */
function readPalette(): Palette {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return {
    colours: {
      scanner: v("--c-scanner", "#06b6d4"),
      planner: v("--c-planner", "#8b5cf6"),
      worker: v("--c-worker", "#f59e0b"),
      auditor: v("--c-auditor", "#10b981"),
      text: v("--c-text", "#e4e4e7"),
    },
    glow: Number.parseFloat(v("--glow", "0.5")) || 0.5,
  };
}

/**
 * A faint field of stars drifting toward you behind the panes. It runs only when it may: effects
 * "full", OS motion not reduced, window visible and not idle. Otherwise the loop is cancelled and the
 * canvas is cleared. 30 fps, and it shifts with the pointer through the shared parallax state.
 */
export function Starfield() {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (el === null || el === undefined || ctx === null || ctx === undefined) return;

    const stars = makeStars(STAR_COUNT);
    let palette = readPalette();
    let width = 0;
    let height = 0;
    let dpr = 1;
    let raf = 0;
    let last = 0;

    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      width = window.innerWidth;
      height = window.innerHeight;
      el.width = Math.floor(width * dpr);
      el.height = Math.floor(height * dpr);
      palette = readPalette();
    };

    const clear = () => {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
    };

    const draw = () => {
      clear();
      for (const s of stars) {
        const p = project(s, width, height, parallax.px, parallax.py);
        if (!visible(p, width, height)) continue;
        ctx.globalAlpha = Math.min(1, p.alpha * palette.glow * 1.6);
        ctx.fillStyle = palette.colours[s.tint];
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.radius, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    };

    const shouldRun = () => may("starfield") && !isIdle() && !document.hidden;

    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (now - last < FRAME_MS) return;
      stepStars(stars, (now - last) / 1000, SPEED);
      last = now;
      draw();
    };

    /** Start or stop the loop to match the current conditions. */
    const sync = () => {
      cancelAnimationFrame(raf);
      raf = 0;
      if (shouldRun()) {
        last = performance.now();
        raf = requestAnimationFrame(tick);
      } else {
        clear(); // switched off or asleep: leave nothing on screen
      }
    };

    resize();
    sync();
    window.addEventListener("resize", resize);
    document.addEventListener("visibilitychange", sync);
    const offIdle = onIdleChange(sync);
    const offPerf = usePerfStore.subscribe(sync);
    // A theme switch changes the colours but not the size: re-read them when the attribute changes.
    const observer = new MutationObserver(() => {
      palette = readPalette();
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", sync);
      offIdle();
      offPerf();
      observer.disconnect();
    };
  }, []);

  return <canvas ref={canvas} aria-hidden className="starfield pointer-events-none fixed inset-0 -z-10 h-full w-full" />;
}
