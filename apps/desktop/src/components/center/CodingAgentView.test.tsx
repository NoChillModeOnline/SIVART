import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  attach: undefined as undefined | (() => Promise<unknown>),
  calls: [] as string[],
  channels: [] as { onmessage?: (bytes: number[]) => void }[],
  written: [] as string[],
}));

vi.mock("@tauri-apps/api/core", () => ({
  isTauri: () => true,
  Channel: class {
    onmessage?: (bytes: number[]) => void;
    constructor() {
      state.channels.push(this);
    }
  },
  invoke: (command: string) => {
    state.calls.push(command);
    return command === "attach_coding_agent" && state.attach ? state.attach() : Promise.resolve();
  },
}));
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    rows = 24;
    cols = 80;
    loadAddon() {}
    open() {}
    reset() {}
    focus() {}
    writeln() {}
    write(bytes: Uint8Array) {
      state.written.push(new TextDecoder().decode(bytes));
    }
    onData() {
      return { dispose() {} };
    }
    dispose() {}
  },
}));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { fit() {} } }));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));

import { useAgentStore } from "../../store/useAgentStore";
import CodingAgentView from "./CodingAgentView";

beforeEach(() => {
  useAgentStore.setState({ projectPath: "" });
  state.attach = undefined;
  state.calls = [];
  state.channels = [];
  state.written = [];
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
});

describe("CodingAgentView after a page reload", () => {
  it("takes a session that is still running back, with its screen and client", async () => {
    state.attach = () => Promise.resolve({ agent: "codex", path: "C:\\work\\repo" });
    render(<CodingAgentView active />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled());
    expect(screen.getByRole("combobox")).toHaveValue("codex");
    expect(screen.getByRole("combobox")).toBeDisabled();
    state.channels[0]!.onmessage?.([...new TextEncoder().encode("what was on screen")]);
    expect(state.written).toEqual(["what was on screen"]);
  });

  it("stays idle when no session is running", async () => {
    state.attach = () => Promise.reject("terminal_not_running");
    render(<CodingAgentView active />);
    await waitFor(() => expect(state.calls).toContain("attach_coding_agent"));
    expect(screen.getByRole("button", { name: "Stop" })).toBeDisabled();
  });

  it("shows the folder the running session is in, not the selected project", async () => {
    state.attach = () => Promise.resolve({ agent: "codex", path: "C:\\work\\other" });
    render(<CodingAgentView active />);
    await waitFor(() => expect(screen.getByText("C:\\work\\other")).toBeInTheDocument());
  });

  it("stays idle when the session ended before the attach answered", async () => {
    let answer: (value: unknown) => void = () => {};
    state.attach = () => new Promise((resolve) => { answer = resolve; });
    render(<CodingAgentView active />);
    await waitFor(() => expect(state.channels.length).toBe(1));
    state.channels[0]!.onmessage?.([]);
    answer({ agent: "claude", path: "C:\\work\\repo" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop" })).toBeDisabled());
    expect(screen.getByRole("combobox")).toBeEnabled();
  });

  it("keeps Start disabled until the attach answers", async () => {
    let answer: (value: unknown) => void = () => {};
    state.attach = () => new Promise((resolve) => { answer = resolve; });
    useAgentStore.setState({ projectPath: "C:\\work\\repo" });
    render(<CodingAgentView active />);
    await waitFor(() => expect(state.calls).toContain("attach_coding_agent"));
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
    answer({ agent: "claude", path: "C:\\work\\repo" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled());
  });

  it("does not end the session when the view unmounts", async () => {
    state.attach = () => Promise.resolve({ agent: "claude", path: "C:\\work\\repo" });
    const view = render(<CodingAgentView active />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled());
    view.unmount();
    expect(state.calls).not.toContain("stop_coding_agent");
  });
});
