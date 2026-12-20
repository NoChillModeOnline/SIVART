import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as halt from "../lib/halt";
import { ipc } from "../lib/ipc";
import { useAgentStore } from "../store/useAgentStore";
import { useArtifactStore } from "../store/useArtifactStore";
import { useUiStore } from "../store/useUiStore";
import { Shell } from "./Shell";

// Heavy browser-only panes are replaced with stubs: this test is about the Shell's own key handling.
vi.mock("../components/center/TerminalView", () => ({ TerminalView: () => <div data-testid="terminal-stub" /> }));
vi.mock("../components/center/DiffView", () => ({ DiffView: () => <div data-testid="diff-stub" /> }));
vi.mock("../components/pipeline/PipelineCanvas", () => ({ PipelineCanvas: () => <div data-testid="dag-stub" /> }));

beforeAll(() => {
  // jsdom has no layout engine; the resizable panels and charts need these.
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", RO);
  window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as never;
});

beforeEach(() => {
  setWidth(1400); // a normal desktop window unless a test says otherwise
  useUiStore.setState({ shortcutsOpen: false, calendarOpen: false, workOrdersOpen: false });
  useAgentStore.setState(useAgentStore.getInitialState(), true);
  vi.spyOn(ipc, "haltAllAgents").mockResolvedValue();
  vi.spyOn(ipc, "readProjectContext").mockRejectedValue("path_denied");
});

/** Set the window width and tell the app, as a real resize would. */
function setWidth(px: number): void {
  Object.defineProperty(window, "innerWidth", { value: px, configurable: true, writable: true });
  window.dispatchEvent(new Event("resize"));
}

const press = (init: KeyboardEventInit & { timeStamp?: number }) =>
  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, ...init }));
  });

describe("calendar main view", () => {
  it("the Calendar rail button opens it over the workspace and a second press closes it", async () => {
    vi.spyOn(ipc, "calendarAccounts").mockResolvedValue({ connections: [] });
    render(<Shell />);
    expect(screen.queryByRole("region", { name: "Calendar" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Calendar" }));
    expect(await screen.findByRole("region", { name: "Calendar" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Calendar" }));
    expect(screen.queryByRole("region", { name: "Calendar" })).toBeNull();
  });
});

describe("work orders main view", () => {
  const order = {
    id: "a1", type: "create_task", status: "awaiting_approval" as const, reason: null, title: "Buy milk",
    approval_request_id: null, created_at: "2026-01-01T11:00:00Z", updated_at: "2026-01-01T11:00:00Z",
  };

  it("the rail button opens it, a second press closes it, and it replaces the calendar", async () => {
    vi.spyOn(ipc, "workOrders").mockResolvedValue([]);
    vi.spyOn(ipc, "calendarAccounts").mockResolvedValue({ connections: [] });
    render(<Shell />);
    expect(screen.queryByRole("region", { name: "Work orders" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Work orders" }));
    expect(await screen.findByRole("region", { name: "Work orders" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Calendar" }));
    expect(await screen.findByRole("region", { name: "Calendar" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Work orders" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Work orders" }));
    fireEvent.click(screen.getByRole("button", { name: "Work orders" }));
    expect(screen.queryByRole("region", { name: "Work orders" })).toBeNull();
  });

  it("the rail button says how many orders need action", async () => {
    vi.spyOn(ipc, "workOrders").mockResolvedValue([order, { ...order, id: "c3", status: "completed" }]);
    render(<Shell />);
    expect(await screen.findByRole("button", { name: "Work orders (1 need action)" })).toBeInTheDocument();
  });
});

describe("global hotkeys", () => {
  it("Ctrl+K opens the command palette and a second press closes it", async () => {
    render(<Shell />);
    expect(screen.queryByLabelText("Command")).toBeNull();
    press({ key: "k", ctrlKey: true });
    expect(await screen.findByLabelText("Command")).toBeInTheDocument();
    press({ key: "K", ctrlKey: true });
    await vi.waitFor(() => expect(screen.queryByLabelText("Command")).toBeNull());
  });

  it("Cmd+K works too", async () => {
    render(<Shell />);
    press({ key: "k", metaKey: true });
    expect(await screen.findByLabelText("Command")).toBeInTheDocument();
  });

  it("two Escapes close together halt all runs; one does not", () => {
    const halted = vi.spyOn(halt, "haltAll").mockResolvedValue(true);
    render(<Shell />);
    press({ key: "Escape" });
    expect(halted).not.toHaveBeenCalled();
    press({ key: "Escape" }); // a second press right after the first
    expect(halted).toHaveBeenCalledTimes(1);
  });

  it("a held-down Escape (auto-repeat) never halts", () => {
    const halted = vi.spyOn(halt, "haltAll").mockResolvedValue(true);
    render(<Shell />);
    press({ key: "Escape" });
    press({ key: "Escape", repeat: true });
    press({ key: "Escape", repeat: true });
    expect(halted).not.toHaveBeenCalled();
  });

  it("? opens the shortcuts list, but not while typing in a field", async () => {
    render(<Shell />);
    const field = document.createElement("input");
    document.body.appendChild(field);
    field.focus();
    fireEvent.keyDown(field, { key: "?", bubbles: true });
    expect(useUiStore.getState().shortcutsOpen).toBe(false);
    field.blur();
    press({ key: "?" });
    expect(useUiStore.getState().shortcutsOpen).toBe(true);
    expect(await screen.findByText("Keyboard shortcuts")).toBeInTheDocument();
    field.remove();
  });

  it("F6 and Shift+F6 move focus between panes and wrap", () => {
    setWidth(1400);
    render(<Shell />);
    const panes = Array.from(document.querySelectorAll<HTMLElement>("[data-pane]"));
    expect(panes.map((p) => p.dataset.pane)).toEqual(
      expect.arrayContaining(["Top bar", "Project", "Pinned context files", "MCP servers", "Token memory gauge",
        "Artifact canvas", "Monaco code diff", "Embedded terminal", "DAG pipeline", "Sub-agents and checkpoints"]),
    );
    press({ key: "F6" });
    expect(document.activeElement).toBe(panes[0]);
    press({ key: "F6" });
    expect(document.activeElement).toBe(panes[1]);
    press({ key: "F6", shiftKey: true });
    expect(document.activeElement).toBe(panes[0]);
    press({ key: "F6", shiftKey: true }); // backwards from the first wraps to the last
    expect(document.activeElement).toBe(panes.at(-1));
  });

  it("below 1100px the context and right columns fold away, leaving four panes", () => {
    setWidth(1000);
    render(<Shell />);
    const names = Array.from(document.querySelectorAll<HTMLElement>("[data-pane]")).map((p) => p.dataset.pane);
    expect(names).toEqual(["Top bar", "Workspace", "Artifact canvas", "Monaco code diff", "Embedded terminal"]);
    expect(screen.getByRole("button", { name: /Context pane \(window too narrow\)/ })).toBeDisabled();
  });

  it("widening the window brings the columns back", () => {
    setWidth(1000);
    render(<Shell />);
    expect(screen.queryByLabelText("Context and tools")).toBeNull();
    act(() => setWidth(1400));
    expect(screen.getByLabelText("Context and tools")).toBeInTheDocument();
  });

  it("removes its listener on unmount", () => {
    const halted = vi.spyOn(halt, "haltAll").mockResolvedValue(true);
    const { unmount } = render(<Shell />);
    unmount();
    press({ key: "Escape" });
    press({ key: "Escape" });
    expect(halted).not.toHaveBeenCalled();
  });
});

it("an idle window shows one workspace card, and any activity brings the three panes back", () => {
  useUiStore.setState({ bottomTab: "terminal" });
  useArtifactStore.setState({ payloads: [] });
  const { unmount } = render(<Shell />);
  expect(screen.getByTestId("workspace-empty")).toBeInTheDocument();
  unmount();
  useArtifactStore.setState({ payloads: [{ title: "t" }] });
  render(<Shell />);
  expect(screen.queryByTestId("workspace-empty")).toBeNull();
  useArtifactStore.setState({ payloads: [] });
});

it("shows the coding and research clients without starting them in browser mode", async () => {
  useUiStore.setState({ bottomTab: "terminal" });
  render(<Shell />);
  fireEvent.click(screen.getByRole("button", { name: "Coding Agents" })); // idle: the workspace card offers it
  const panel = await screen.findByRole("tabpanel", { name: "Coding agents" });
  expect(panel).toBeVisible();
  expect(screen.getByRole("option", { name: /Claude Code/ })).toBeInTheDocument();
  expect(screen.getByRole("option", { name: /Codex/ })).toBeInTheDocument();
  expect(screen.getByRole("option", { name: /Gemini/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Perplexity/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
  fireEvent.click(screen.getByRole("tab", { name: "terminal" }));
});
