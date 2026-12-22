import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { usePerfStore } from "../../lib/perf";
import { initialNodes, usePipelineStore } from "../../store/usePipelineStore";
import { useUiStore } from "../../store/useUiStore";
import { DagViewSwitch } from "./DagViewSwitch";
import Pipeline3D from "./Pipeline3D";

// A stand-in for WebGLRenderer: jsdom has no GPU. It records what the scene asks of it.
const gl = vi.hoisted(() => ({
  available: true,
  made: [] as Array<{
    renders: number;
    sizes: Array<[number, number]>;
    disposed: boolean;
    contextLost: boolean;
    el: HTMLCanvasElement;
  }>,
}));

vi.mock("three", async (importOriginal) => {
  const real = await importOriginal<typeof import("three")>();
  class FakeRenderer {
    domElement = document.createElement("canvas");
    rec = { renders: 0, sizes: [] as Array<[number, number]>, disposed: false, contextLost: false, el: this.domElement };
    constructor() {
      if (!gl.available) throw new Error("Error creating WebGL context.");
      gl.made.push(this.rec);
    }
    setPixelRatio() {}
    setClearColor() {}
    setSize(w: number, h: number) {
      this.rec.sizes.push([w, h]);
    }
    render() {
      this.rec.renders++;
    }
    dispose() {
      this.rec.disposed = true;
    }
    forceContextLoss() {
      this.rec.contextLost = true;
    }
  }
  return { ...real, WebGLRenderer: FakeRenderer };
});

let frames: FrameRequestCallback[] = [];
const runFrame = (ms: number) => act(() => frames.splice(0).forEach((f) => f(ms)));

function setMotion(reduced: boolean) {
  window.matchMedia = ((q: string) => ({ matches: reduced && q.includes("reduce"), media: q })) as never;
}

beforeEach(() => {
  gl.available = true;
  gl.made.length = 0;
  frames = [];
  usePipelineStore.setState({ nodes: initialNodes() });
  vi.stubGlobal("requestAnimationFrame", (f: FrameRequestCallback) => frames.push(f));
  vi.stubGlobal("cancelAnimationFrame", () => undefined);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  setMotion(false);
});
afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("Pipeline3D", () => {
  it("draws frames, labels each stage and shows live status as the store changes", () => {
    render(<Pipeline3D />);
    expect(gl.made).toHaveLength(1);
    runFrame(100);
    expect(gl.made[0]?.renders).toBeGreaterThan(0);
    expect(screen.getByTestId("label-SCANNER")).toHaveTextContent("SCANNER · idle");

    act(() => usePipelineStore.getState().setStatus("WORKER", "running"));
    runFrame(200);
    expect(screen.getByTestId("label-WORKER")).toHaveTextContent("WORKER · running");
    act(() => usePipelineStore.getState().setStatus("AUDITOR", "blocked_for_approval"));
    runFrame(300);
    expect(screen.getByTestId("label-AUDITOR")).toHaveTextContent("AUDITOR · blocked for approval");
  });

  it("names the model a stage is using", () => {
    render(<Pipeline3D />);
    act(() => usePipelineStore.getState().patchNode("PLANNER", { model: "qwen3.6:35b-a3b" }));
    expect(screen.getByTestId("label-PLANNER")).toHaveTextContent("qwen3.6:35b-a3b");
    expect(screen.getByTestId("label-WORKER")).not.toHaveTextContent("qwen");
  });

  it("draws every frame at full effects but caps the rate at balanced", () => {
    usePerfStore.setState({ effects: "full", autoBattery: false });
    const { unmount } = render(<Pipeline3D />);
    runFrame(100);
    runFrame(110);
    expect(gl.made[0]?.renders).toBe(2);
    unmount();

    gl.made.length = 0;
    usePerfStore.setState({ effects: "balanced" });
    render(<Pipeline3D />);
    runFrame(100);
    runFrame(110); // 10 ms later: under the 30 fps cap, skipped
    expect(gl.made[0]?.renders).toBe(1);
    runFrame(140);
    expect(gl.made[0]?.renders).toBe(2);
  });

  it("keeps animating while the pointer moves over it", () => {
    render(<Pipeline3D />);
    const scene = screen.getByTestId("pipeline-3d");
    fireEvent.pointerMove(scene, { clientX: 10, clientY: 10 });
    runFrame(100);
    runFrame(200);
    expect(gl.made[0]?.renders).toBeGreaterThanOrEqual(2);
  });

  it("frees the GPU renderer and removes the canvas on unmount, and stops the loop", () => {
    const { unmount } = render(<Pipeline3D />);
    const rec = gl.made[0];
    expect(rec?.el.isConnected).toBe(true);
    unmount();
    expect(rec?.disposed).toBe(true);
    expect(rec?.contextLost).toBe(true);
    expect(rec?.el.isConnected).toBe(false);
  });

  it("draws one still frame, not a loop, when the OS asks for reduced motion", () => {
    setMotion(true);
    render(<Pipeline3D />);
    expect(frames).toHaveLength(0); // no animation loop was scheduled
    const first = gl.made[0]?.renders ?? 0;
    expect(first).toBe(1);
    act(() => usePipelineStore.getState().setStatus("PLANNER", "completed"));
    expect(gl.made[0]?.renders).toBe(2); // redraws on a change, once
    expect(screen.getByTestId("label-PLANNER")).toHaveTextContent("PLANNER · completed");
  });

  it("explains itself and falls back when there is no WebGL", () => {
    gl.available = false;
    render(<Pipeline3D />);
    expect(screen.getByRole("status")).toHaveTextContent(/needs WebGL/);
    expect(screen.queryByTestId("pipeline-3d")).toBeNull();
  });
});

describe("DagViewSwitch", () => {
  it("switches between 2D and 3D and remembers the choice", () => {
    useUiStore.setState({ dagView: "2d" });
    render(<DagViewSwitch />);
    expect(screen.getByRole("radio", { name: "2d" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "3d" }));
    expect(useUiStore.getState().dagView).toBe("3d");
    expect(localStorage.getItem("sivart.dagView")).toBe("3d");
    expect(screen.getByRole("radio", { name: "3d" })).toBeChecked();
    fireEvent.click(screen.getByRole("radio", { name: "2d" }));
    expect(localStorage.getItem("sivart.dagView")).toBe("2d");
  });
});
