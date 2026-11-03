import { useEffect, useRef } from "react";
import { makeStars, project, stepStars, visible, type Tint } from "../../lib/starfield";

const STAR_COUNT = 110;
const SPEED = 0.045; // depth units per second: a slow drift, not a warp
const FRAME_MS = 1000 / 30; // 30 fps is plenty for a backdrop

function readColours(): Record<Tint, string> {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return {
    scanner: v("--c-scanner", "#06b6d4"),
    planner: v("--c-planner", "#8b5cf6"),
    worker: v("--c-worker", "#f59e0b"),
    auditor: v("--c-auditor", "#10b981"),
    text: v("--c-text", "#e4e4e7"),
  };
}

/**
 * A faint field of stars drifting toward you behind the panes. It shifts with the pointer (--px/--py),
 * runs at 30 fps, pauses while the window is hidden, draws one still frame when motion is reduced,
 * and scales its brightness with the theme's --glow so Light theme stays clean.
 */
export function Starfield() {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext("2d");
    if (el === null || el === undefined || ctx === null || ctx === undefined) return;

    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
    const stars = makeStars(STAR_COUNT);
    let colours = readColours();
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
      colours = readColours(); // also picks up a theme change that triggered a resize
    };

    const draw = () => {
      const root = getComputedStyle(document.documentElement);
      const px = Number.parseFloat(root.getPropertyValue("--px")) || 0;
      const py = Number.parseFloat(root.getPropertyValue("--py")) || 0;
      const glow = Number.parseFloat(root.getPropertyValue("--glow")) || 0.5;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      for (const s of stars) {
        const p = project(s, width, height, px, py);
        if (!visible(p, width, height)) continue;
        ctx.globalAlpha = Math.min(1, p.alpha * glow * 1.6);
        ctx.fillStyle = colours[s.tint];
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.radius, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    };

    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (now - last < FRAME_MS) return;
      stepStars(stars, (now - last) / 1000, SPEED);
      last = now;
      draw();
    };

    const onVisibility = () => {
      cancelAnimationFrame(raf);
      if (!document.hidden && !reduced) {
        last = performance.now();
        raf = requestAnimationFrame(tick);
      }
    };

    resize();
    draw();
    if (!reduced) {
      last = performance.now();
      raf = requestAnimationFrame(tick);
    }
    window.addEventListener("resize", resize);
    document.addEventListener("visibilitychange", onVisibility);
    // A theme switch changes the colours but not the size: re-read them when the attribute changes.
    const observer = new MutationObserver(() => {
      colours = readColours();
      if (reduced) draw();
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", onVisibility);
      observer.disconnect();
    };
  }, []);

  return <canvas ref={canvas} aria-hidden className="pointer-events-none fixed inset-0 -z-10 h-full w-full" />;
}
