import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { RunsPanel } from "../components/center/RunsPanel";
import { WORKER_COMMAND, WorkerBanner } from "../components/WorkerBanner";
import { useRunsStore } from "../store/useRunsStore";
import { useSystemStore } from "../store/useSystemStore";
import { onRunListState, onWorkerState } from "./events";
import { isRunListState, isStateTransition, isWorkerState } from "./guards";
import type { RunSummary } from "./types";

const run = (id: string, status: string): RunSummary => ({
  id, skill_id: "project-status", status, error_type: null, input: {},
  created_at: "2026-01-01T00:00:00Z", started_at: null, finished_at: null,
});

beforeEach(() => {
  useSystemStore.setState({ worker: null });
  useRunsStore.setState({ runs: [], selectedId: null, unseenFailed: [], loaded: false, listError: null });
});

describe("the worker banner", () => {
  it("tells the owner no worker is running, with the command to start one", () => {
    useSystemStore.setState({ worker: { state: "absent", reason: null } });
    render(<WorkerBanner />);

    const banner = screen.getByRole("status");
    expect(banner.textContent).toContain("No worker running");
    expect(banner.textContent).toContain("runs will wait");
    expect(banner.textContent).toContain(WORKER_COMMAND);
    expect(WORKER_COMMAND).toBe("uv run python -m apps.worker.main --serve");
  });

  it("says nothing while a worker is running or before the first answer", () => {
    const { container, rerender } = render(<WorkerBanner />);
    expect(container).toBeEmptyDOMElement(); // no answer yet

    useSystemStore.setState({ worker: { state: "running", reason: null } });
    rerender(<WorkerBanner />);
    expect(container).toBeEmptyDOMElement();
  });

  it("says it does not know, and never claims there is no worker, when the check failed", () => {
    useSystemStore.setState({ worker: { state: "unknown", reason: "unreachable" } });
    render(<WorkerBanner />);

    const note = screen.getByRole("status");
    expect(note.textContent).toContain("Worker status unknown");
    expect(note.textContent).toContain("unreachable");
    expect(note.textContent).not.toContain("No worker running");
    expect(note.textContent).not.toContain(WORKER_COMMAND); // no advice to start something it is unsure about
  });

  it("follows the store: it appears when the worker goes away and disappears when it returns", () => {
    render(<WorkerBanner />);
    expect(screen.queryByRole("status")).toBeNull();

    act(() => onWorkerState("absent", null));
    expect(screen.getByRole("status").textContent).toContain("No worker running");

    act(() => onWorkerState("running", null));
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("the run list when a refresh fails", () => {
  it("keeps the last runs on screen and says they were not refreshed", () => {
    useRunsStore.getState().setRuns([run("a", "succeeded")]);
    render(<RunsPanel />);
    expect(screen.queryByText(/not refreshed/i)).toBeNull();

    act(() => onRunListState("rate_limited"));

    expect(screen.getByText(/Run list not refreshed/).textContent).toContain("rate_limited");
    expect(screen.getByRole("list", { name: "Runs" })).toBeInTheDocument(); // the rows stay
  });

  it("never reads a failed refresh as 'no runs'", () => {
    render(<RunsPanel />);
    expect(screen.getByText(/No runs yet/)).toBeInTheDocument();

    act(() => onRunListState("unauthorized"));

    expect(screen.queryByText(/No runs yet/)).toBeNull();
    expect(screen.getByText(/Could not load the runs/).textContent).toContain("unauthorized");
  });

  it("clears the notice when the poll recovers", () => {
    useRunsStore.getState().setRuns([run("a", "succeeded")]);
    render(<RunsPanel />);
    act(() => onRunListState("unreachable"));
    expect(screen.getByText(/not refreshed/i)).toBeInTheDocument();

    act(() => onRunListState(null));

    expect(screen.queryByText(/not refreshed/i)).toBeNull();
  });

  it("shows the worker banner in the Runs tab too", () => {
    useRunsStore.getState().setRuns([run("a", "queued")]);
    useSystemStore.setState({ worker: { state: "absent", reason: null } });

    render(<RunsPanel />);

    expect(screen.getByText(/No worker running/)).toBeInTheDocument();
  });
});

describe("the worker and run-list events", () => {
  it("record the worker state and its reason", () => {
    onWorkerState("unknown", "worker_unknown");
    expect(useSystemStore.getState().worker).toEqual({ state: "unknown", reason: "worker_unknown" });
  });

  it("record and clear the list error without touching the runs", () => {
    useRunsStore.getState().setRuns([run("a", "running")]);
    onRunListState("bad_response");
    expect(useRunsStore.getState().listError).toBe("bad_response");
    expect(useRunsStore.getState().runs).toHaveLength(1);

    onRunListState(null);
    expect(useRunsStore.getState().listError).toBeNull();
  });
});

describe("guards for the new payloads", () => {
  it("accept only a known worker state with a reason or null", () => {
    expect(isWorkerState({ state: "running", reason: null })).toBe(true);
    expect(isWorkerState({ state: "absent", reason: null })).toBe(true);
    expect(isWorkerState({ state: "unknown", reason: "unreachable" })).toBe(true);
    for (const bad of [
      { state: "banana", reason: null },
      { state: "running" }, // reason missing
      { state: "running", reason: 5 },
      { reason: null },
      null,
      "running",
    ]) {
      expect(isWorkerState(bad)).toBe(false);
    }
  });

  it("accept a run-list state with a reason or null, and nothing else", () => {
    expect(isRunListState({ reason: null })).toBe(true);
    expect(isRunListState({ reason: "rate_limited" })).toBe(true);
    for (const bad of [{}, { reason: 1 }, null, [], "x"]) expect(isRunListState(bad)).toBe(false);
  });

  it("let a queued transition through: the Rust side sends it and a dropped event would be silent", () => {
    const event = { run_id: "r", stage: "SCANNER", status: "queued", at: "" };
    expect(isStateTransition(event)).toBe(true);
    expect(isStateTransition({ ...event, status: "banana" })).toBe(false);
  });
});
