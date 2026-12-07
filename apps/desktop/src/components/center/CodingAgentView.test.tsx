import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  agents: undefined as unknown,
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
    if (command === "list_coding_agents") return Promise.resolve(state.agents);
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
  state.attach = undefined;
  state.agents = undefined;
  state.calls = [];
  state.channels = [];
  state.written = [];
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
});

describe("CodingAgentView folder", () => {
  it("shows a plain Windows path, not the verbatim one", () => {
    useAgentStore.setState({ projectPath: "\\\\?\\D:\\App Development\\SIVART" });
    state.attach = () => Promise.reject("terminal_not_running");
    render(<CodingAgentView active />);
    expect(screen.getByText("D:\\App Development\\SIVART")).toBeInTheDocument();
    useAgentStore.setState({ projectPath: "" });
  });
});

describe("CodingAgentView installed clients", () => {
  it("greys out the ones that are not installed and starts on one that is", async () => {
    state.attach = () => Promise.reject("terminal_not_running");
    state.agents = [
      { id: "claude", installed: false },
      { id: "codex", installed: true },
      { id: "gemini", installed: false },
    ];
    render(<CodingAgentView active />);
    const missing = await screen.findByRole("option", { name: /Claude Code.*\(not installed\)/ });
    expect(missing).toBeDisabled();
    expect(screen.getByRole("option", { name: /Codex/ })).toBeEnabled();
    await waitFor(() => expect(screen.getByRole("combobox")).toHaveValue("codex"));
  });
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

  it("does not end the session when the view unmounts", async () => {
    state.attach = () => Promise.resolve({ agent: "claude", path: "C:\\work\\repo" });
    const view = render(<CodingAgentView active />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled());
    view.unmount();
    expect(state.calls).not.toContain("stop_coding_agent");
  });
});
