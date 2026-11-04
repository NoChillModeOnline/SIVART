import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PerformanceDialog } from "../components/PerformanceDialog";
import { Backdrop } from "../components/ui/Backdrop";
import { useSystemStore } from "../store/useSystemStore";
import { isIdle, setIdle } from "./idle";
import {
  allowed, applyEffects, currentEffects, effectiveEffects, may, powerPreference, renderBudget, usePerfStore,
} from "./perf";
import { publishParallax } from "./useParallax";
import { FPS_EVERY_MS, useHudSampler } from "./useHudSampler";
import { renderHook } from "@testing-library/react";

const reset = () => {
  usePerfStore.setState({ effects: "full", gpu: "high", autoBattery: true, onBattery: false, dialogOpen: false });
  localStorage.clear();
};
const setReduced = (on: boolean) => {
  window.matchMedia = ((q: string) => ({ matches: on && q.includes("reduce"), media: q })) as never;
};

beforeEach(() => {
  reset();
  setReduced(false);
});
afterEach(() => {
  setIdle(false);
  publishParallax(0, 0);
  vi.useRealTimers();
});

describe("effects levels", () => {
  it("full allows everything, balanced drops depth effects, off allows nothing", () => {
    expect(allowed("starfield", "full", false)).toBe(true);
    expect(allowed("starfield", "balanced", false)).toBe(false);
    expect(allowed("tilt", "balanced", false)).toBe(false);
    expect(allowed("status", "balanced", false)).toBe(true);
    expect(allowed("status", "off", false)).toBe(false);
  });

  it("the OS reduce-motion setting beats every level", () => {
    expect(allowed("status", "full", true)).toBe(false);
    setReduced(true);
    expect(may("starfield")).toBe(false);
    expect(may("status")).toBe(false);
  });

  it("full becomes balanced on battery only when the option is on", () => {
    expect(effectiveEffects("full", true, true)).toBe("balanced");
    expect(effectiveEffects("full", false, true)).toBe("full");
    expect(effectiveEffects("off", true, true)).toBe("off");
    usePerfStore.getState().setOnBattery(true);
    expect(currentEffects()).toBe("balanced");
    expect(may("tilt")).toBe(false);
  });

  it("maps the GPU choice to a WebGL power preference", () => {
    expect(powerPreference("high")).toBe("high-performance");
    expect(powerPreference("default")).toBe("default");
    expect(powerPreference("low")).toBe("low-power");
  });

  it("starts balanced on the system's graphics choice when nothing is saved", async () => {
    vi.resetModules();
    localStorage.clear();
    const fresh = await import("./perf");
    expect(fresh.usePerfStore.getState()).toMatchObject({ effects: "balanced", gpu: "default", autoBattery: true });
  });

  it("only full effects get the sharp, uncapped 3D render", () => {
    expect(renderBudget("full")).toEqual({ maxPixelRatio: 2, frameMs: 0 });
    expect(renderBudget("balanced")).toEqual({ maxPixelRatio: 1, frameMs: 33 });
    expect(renderBudget("off").maxPixelRatio).toBe(1);
  });

  it("remembers choices and mirrors the level onto the root element", () => {
    usePerfStore.getState().setEffects("off");
    expect(JSON.parse(localStorage.getItem("sivart.perf") ?? "{}")).toMatchObject({ effects: "off", gpu: "high" });
    applyEffects();
    expect(document.documentElement.dataset.fx).toBe("off");
  });
});

describe("idle", () => {
  it("sets and clears data-idle and tells listeners", () => {
    setIdle(true);
    expect(isIdle()).toBe(true);
    expect(document.documentElement.dataset.idle).toBe("1");
    setIdle(false);
    expect(document.documentElement.dataset.idle).toBeUndefined();
  });
});

describe("parallax backdrop", () => {
  it("sets the pointer offset on its own element only, not on the root", () => {
    const { container } = render(<Backdrop />);
    act(() => publishParallax(0.5, -0.25));
    const el = container.querySelector<HTMLElement>(".backdrop");
    expect(el?.style.getPropertyValue("--px")).toBe("0.5");
    expect(el?.style.getPropertyValue("--py")).toBe("-0.25");
    expect(document.documentElement.style.getPropertyValue("--px")).toBe("");
  });
});

describe("HUD sampler", () => {
  it("measures FPS in a short burst, not a permanent loop, and skips it while idle", () => {
    vi.useFakeTimers();
    let t = 0;
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => frames.push(cb));
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => undefined);
    useSystemStore.getState().setFps(0);
    const { unmount } = renderHook(() => useHudSampler());
    const run = () => {
      for (let i = 0; i < 70; i++) {
        t += 16.7;
        frames.splice(0).forEach((cb) => cb(t));
      }
    };
    run();
    expect(useSystemStore.getState().fps).toBeGreaterThan(50);
    expect(frames).toHaveLength(0); // the burst ended: nothing keeps requesting frames

    setIdle(true);
    useSystemStore.getState().setFps(0);
    vi.advanceTimersByTime(FPS_EVERY_MS + 10);
    expect(frames).toHaveLength(0); // idle: no new burst
    unmount();
  });
});

describe("PerformanceDialog", () => {
  it("changes the effects level, GPU choice and battery rule", () => {
    usePerfStore.getState().setDialogOpen(true);
    render(<PerformanceDialog />);
    fireEvent.click(screen.getByRole("radio", { name: "Balanced" }));
    expect(usePerfStore.getState().effects).toBe("balanced");
    fireEvent.click(screen.getByRole("radio", { name: "Low" }));
    expect(usePerfStore.getState().gpu).toBe("low");
    fireEvent.click(screen.getByRole("checkbox", { name: /battery/i }));
    expect(usePerfStore.getState().autoBattery).toBe(false);
  });
});
