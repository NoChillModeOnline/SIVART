import { beforeEach, describe, expect, it } from "vitest";
import { usePipelineStore } from "../store/usePipelineStore";
import { useRunsStore } from "../store/useRunsStore";
import { isStageEvent } from "./guards";
import { applyDag, deriveStages, shownRun } from "./stages";
import { STAGES, type NodeStatus, type RunSummary } from "./types";

const run = (id: string, status: string, error: string | null = null): RunSummary => ({
  id, skill_id: "project-status", status, error_type: error, input: {},
  created_at: "2026-01-01T00:00:00Z", started_at: null, finished_at: null,
});
const stage = (id: string) => usePipelineStore.getState().nodes.find((n) => n.id === id);
const statuses = () => ["scanner", "planner", "worker", "auditor"].map((id) => stage(id)?.data.status);

beforeEach(() => {
  usePipelineStore.getState().reset();
  useRunsStore.setState({ runs: [], selectedId: null, unseenFailed: [], loaded: false, reports: {} });
});

describe("deriveStages", () => {
  const table: [string, NodeStatus[]][] = [
    ["queued", ["queued", "not_reported", "idle", "idle"]],
    ["running", ["completed", "not_reported", "running", "idle"]],
    ["cancelling", ["completed", "not_reported", "running", "idle"]],
    ["awaiting_approval", ["completed", "not_reported", "blocked_for_approval", "idle"]],
    ["succeeded", ["completed", "not_reported", "completed", "completed"]],
    ["failed", ["completed", "not_reported", "failed", "idle"]],
    ["cancelled", ["completed", "not_reported", "failed", "idle"]],
  ];

  it.each(table)("a %s run is shown as %j", (status, want) => {
    const derived = deriveStages(status);
    expect(STAGES.map((s) => derived[s])).toEqual(want);
  });

  it("shows nothing for no run and for a status it does not know", () => {
    for (const status of [null, "mystery", ""]) {
      expect(STAGES.map((s) => deriveStages(status)[s])).toEqual(["idle", "idle", "idle", "idle"]);
    }
  });

  it("never claims the Planner did anything: skills do not report planning", () => {
    for (const [status] of table) {
      expect(deriveStages(status).PLANNER).not.toBe("completed");
      expect(deriveStages(status).PLANNER).not.toBe("running");
    }
  });
});

describe("shownRun", () => {
  it("is the selected run, else the newest, else nothing", () => {
    const runs = [run("new", "running"), run("old", "succeeded")];
    expect(shownRun(runs, "old")?.id).toBe("old");
    expect(shownRun(runs, null)?.id).toBe("new");
    expect(shownRun(runs, "gone")?.id).toBe("new"); // a selection that left the list falls back
    expect(shownRun([], null)).toBeNull();
  });
});

describe("the DAG follows one run, recomputed from its status", () => {
  it("shows the newest run's stages and nothing when there are no runs", () => {
    expect(statuses()).toEqual(["idle", "idle", "idle", "idle"]);

    useRunsStore.getState().setRuns([run("a", "running")]);
    expect(statuses()).toEqual(["completed", "not_reported", "running", "idle"]);

    useRunsStore.getState().setRuns([]);
    expect(statuses()).toEqual(["idle", "idle", "idle", "idle"]);
  });

  it("starts a new run clean: a finished run's colours do not carry over", () => {
    useRunsStore.getState().setRuns([run("first", "succeeded")]);
    expect(statuses()).toEqual(["completed", "not_reported", "completed", "completed"]);

    useRunsStore.getState().setRuns([run("second", "queued"), run("first", "succeeded")]);

    expect(statuses()).toEqual(["queued", "not_reported", "idle", "idle"]);
  });

  it("clears a failed run's note when the next run is shown", () => {
    useRunsStore.getState().setRuns([run("bad", "failed", "TimeoutError")]);
    expect(stage("worker")?.data.note).toBe("TimeoutError");

    useRunsStore.getState().setRuns([run("next", "queued"), run("bad", "failed", "TimeoutError")]);

    expect(stage("worker")?.data.note).toBeNull();
  });

  it("follows the selected run, and goes back to the newest when it is cleared", () => {
    const runs = [run("new", "queued"), run("old", "succeeded")];
    useRunsStore.getState().setRuns(runs);
    expect(statuses()[3]).toBe("idle");

    useRunsStore.getState().select("old");
    expect(statuses()).toEqual(["completed", "not_reported", "completed", "completed"]);

    useRunsStore.getState().select(null);
    expect(statuses()).toEqual(["queued", "not_reported", "idle", "idle"]);
  });

  it("lets data flow only out of a running stage, never out of a waiting one", () => {
    useRunsStore.getState().setRuns([run("a", "running")]);
    const flowing = () => usePipelineStore.getState().edges.map((e) => [e.source, e.data?.flowing]);
    expect(flowing()).toContainEqual(["worker", true]);
    expect(flowing()).toContainEqual(["scanner", false]);

    useRunsStore.getState().setRuns([run("b", "queued")]);
    expect(usePipelineStore.getState().edges.every((e) => e.data?.flowing === false)).toBe(true);
  });

  it("applyDag can be called on its own and gives the same picture", () => {
    useRunsStore.setState({ runs: [run("a", "awaiting_approval")], selectedId: null });
    applyDag();
    expect(statuses()).toEqual(["completed", "not_reported", "blocked_for_approval", "idle"]);
  });
});

describe("reported stages", () => {
  const nodeModel = (id: string) => stage(id)?.data.model;

  it("draws what the run reported instead of the derived guess", () => {
    useRunsStore.getState().setRuns([run("r1", "running")]);
    useRunsStore.getState().report({ run_id: "r1", stage: "SCANNER", state: "completed", model: "a" });
    useRunsStore.getState().report({ run_id: "r1", stage: "PLANNER", state: "running", model: "b" });
    applyDag();
    expect(statuses()).toEqual(["completed", "running", "idle", "idle"]);
    expect([nodeModel("scanner"), nodeModel("planner"), nodeModel("worker")]).toEqual(["a", "b", null]);
  });

  it("believes a running stage while the run list still says queued", () => {
    useRunsStore.getState().setRuns([run("r1", "queued")]);
    useRunsStore.getState().report({ run_id: "r1", stage: "SCANNER", state: "running", model: "a" });
    applyDag();
    expect(statuses()).toEqual(["running", "idle", "idle", "idle"]);
  });

  it("draws stages that had no model as not run, never completed", () => {
    useRunsStore.getState().setRuns([run("r1", "succeeded")]);
    for (const stage of STAGES) {
      expect(isStageEvent({ run_id: "r1", stage, state: "not_run", model: null })).toBe(true);
      useRunsStore.getState().report({ run_id: "r1", stage, state: "not_run", model: null });
    }
    applyDag();
    expect(statuses()).toEqual(["not_run", "not_run", "not_run", "not_run"]);
  });

  it("never leaves a finished run with a stage still running, and forgets it for another run", () => {
    useRunsStore.getState().report({ run_id: "r1", stage: "WORKER", state: "running", model: "a" });
    useRunsStore.getState().setRuns([run("r1", "cancelled")]);
    applyDag();
    expect(statuses()).toEqual(["idle", "idle", "failed", "idle"]);
    useRunsStore.getState().setRuns([run("r2", "succeeded")]);
    applyDag();
    expect(statuses()).toEqual(["completed", "not_reported", "completed", "completed"]);
    expect(nodeModel("worker")).toBeNull();
  });
});
