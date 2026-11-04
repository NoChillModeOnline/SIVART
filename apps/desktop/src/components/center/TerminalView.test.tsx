import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ webglThrows: false, loaded: [] as unknown[], disposed: 0 }));

vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    loadAddon(a: unknown) {
      if (a instanceof Object && "gl" in a && state.webglThrows) throw new Error("no webgl");
      state.loaded.push(a);
    }
    open() {}
    write() {}
    reset() {}
    clear() {}
    dispose() {
      state.disposed += 1;
    }
    options = {};
  },
}));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { proposeDimensions() {} fit() {} } }));
vi.mock("@xterm/addon-webgl", () => ({
  WebglAddon: class {
    gl = true;
    onContextLoss() {}
    dispose() {}
  },
}));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));

import { usePerfStore } from "../../lib/perf";
import { TerminalView } from "./TerminalView";

beforeEach(() => {
  usePerfStore.setState({ gpu: "high" });
  state.webglThrows = false;
  state.loaded = [];
  state.disposed = 0;
  window.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as never;
});

describe("TerminalView GPU rendering", () => {
  it("loads the WebGL renderer when available", () => {
    render(<TerminalView />);
    expect(state.loaded.some((a) => a instanceof Object && "gl" in a)).toBe(true);
  });

  it("keeps the DOM renderer, with no WebGL context, when the GPU choice is Low", () => {
    usePerfStore.setState({ gpu: "low" });
    render(<TerminalView />);
    expect(state.loaded.some((a) => a instanceof Object && "gl" in a)).toBe(false);
  });

  it("falls back to the DOM renderer when WebGL cannot start", () => {
    state.webglThrows = true;
    const { unmount } = render(<TerminalView />);
    expect(state.loaded.some((a) => a instanceof Object && "gl" in a)).toBe(false);
    unmount();
    expect(state.disposed).toBe(1); // the terminal still mounted and tore down cleanly
  });
});
