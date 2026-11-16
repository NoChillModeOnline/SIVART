import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fieldsFor } from "../components/RunDialog";
import { useRunsStore } from "../store/useRunsStore";
import { useSystemStore } from "../store/useSystemStore";
import {
  arrayOf, isContextManifest, isEnvStatus, isMcpStatus, isPendingApproval, isRecord, isRunReport,
  isRunSummary, isStateTransition, isStdoutEvent, isSystemStats, verified,
} from "./guards";

const handlers = new Map<string, (e: { payload: unknown }) => void>();
const invokeMock = vi.fn<(cmd: string, args?: unknown) => Promise<unknown>>();

vi.mock("@tauri-apps/api/event", () => ({
  listen: (channel: string, fn: (e: { payload: unknown }) => void) => {
    handlers.set(channel, fn);
    return Promise.resolve(() => handlers.delete(channel));
  },
}));
vi.mock("@tauri-apps/api/core", () => ({ invoke: (cmd: string, args?: unknown) => invokeMock(cmd, args) }));

const run = {
  id: "r", skill_id: "s", status: "running", error_type: null, input: {},
  created_at: "t", started_at: null, finished_at: null,
};

describe("guards accept real shapes and reject near-misses", () => {
  it("stdout", () => {
    expect(isStdoutEvent({ run_id: "r", stream: "stdout", text: "x" })).toBe(true);
    expect(isStdoutEvent({ run_id: "r", stream: "other", text: "x" })).toBe(false);
    expect(isStdoutEvent({ run_id: 1, stream: "stdout", text: "x" })).toBe(false);
    expect(isStdoutEvent(null)).toBe(false);
  });

  it("state transitions: stage and status must be known values", () => {
    const ok = { run_id: "r", stage: "WORKER", status: "running", at: "t", skill_id: "s", detail: null };
    expect(isStateTransition(ok)).toBe(true);
    expect(isStateTransition({ ...ok, stage: null })).toBe(true);
    expect(isStateTransition({ ...ok, stage: "HACKER" })).toBe(false);
    expect(isStateTransition({ ...ok, status: "exploded" })).toBe(false);
  });

  it("run summaries need an object input and string-or-null times", () => {
    expect(isRunSummary(run)).toBe(true);
    expect(isRunSummary({ ...run, input: [] })).toBe(false);
    expect(isRunSummary({ ...run, started_at: 5 })).toBe(false);
    expect(arrayOf(isRunSummary)([run, run])).toBe(true);
    expect(arrayOf(isRunSummary)([run, { id: "x" }])).toBe(false);
    expect(arrayOf(isRunSummary)("nope")).toBe(false);
  });

  it("approvals, mcp status, system stats, env status, report, manifest", () => {
    expect(isPendingApproval({ id: "p", tool: "t", arguments: {}, hidden_fields: ["a"], expires_at: "" })).toBe(true);
    expect(isPendingApproval({ id: "p", tool: "t", hidden_fields: "a", expires_at: "" })).toBe(false);
    const tool = { name: "n", description: "d", schema: null };
    expect(isMcpStatus({ server: "s", connected: true, latency_ms: 3, tools: [tool] })).toBe(true);
    expect(isMcpStatus({ server: "s", connected: true, latency_ms: null, tools: [{ name: 1 }] })).toBe(false);
    expect(isSystemStats({ cpu_pct: 1, mem_pct: 2, mem_used_gb: 3, net_mbps: 4 })).toBe(true);
    expect(isSystemStats({ cpu_pct: Number.NaN, mem_pct: 2, mem_used_gb: 3, net_mbps: 4 })).toBe(false);
    const env = { found: true, has_token: false, path: null, api_base: "http://127.0.0.1:8000", api_source: "default" };
    expect(isEnvStatus(env)).toBe(true);
    expect(isEnvStatus({ ...env, api_base: null })).toBe(true); // an address the app refuses is not shown
    expect(isEnvStatus({ ...env, has_token: "yes" })).toBe(false);
    expect(isEnvStatus({ ...env, api_source: 3 })).toBe(false);
    expect(isEnvStatus({ found: true, has_token: false, path: null })).toBe(false);
    expect(isRunReport({ text: null, truncated: false })).toBe(true);
    expect(isRunReport({ text: 5, truncated: false })).toBe(false);
    const file = { name: "CLAUDE.md", present: true, size_bytes: 1, est_tokens: 0 };
    expect(isContextManifest({ root: "r", origin: null, files: [file] })).toBe(true);
    expect(isContextManifest({ root: "r", files: [{ name: "x" }] })).toBe(false);
  });

  it("isRecord excludes arrays and null, and verified throws a reason code", () => {
    expect(isRecord({})).toBe(true);
    expect(isRecord([])).toBe(false);
    expect(isRecord(null)).toBe(false);
    expect(() => verified(isRecord, 1)).toThrow("bad_response");
  });
});

describe("fieldsFor survives a hostile or odd skill schema", () => {
  it.each([
    null, undefined, "str", 5, [],
    { properties: null }, { properties: [] }, { properties: "x" },
    { properties: { a: null, b: 5, c: "s", d: [] } },
  ])("%j gives no fields and no crash", (schema) => {
    expect(fieldsFor(schema)).toEqual([]);
  });

  it("keeps the good properties around bad ones and ignores a malformed required list", () => {
    const schema = { properties: { ok: { type: "boolean", title: 5 }, bad: null }, required: "ok" };
    expect(fieldsFor(schema)).toEqual([{ name: "ok", type: "boolean", title: "ok", required: false }]);
    expect(fieldsFor({ properties: { p: {} }, required: ["p", 7] })).toEqual([
      { name: "p", type: "string", title: "p", required: true },
    ]);
  });
});

describe("the IPC boundary", () => {
  beforeEach(async () => {
    handlers.clear();
    invokeMock.mockReset();
    Object.defineProperty(window, "__TAURI_INTERNALS__", { value: {}, configurable: true });
    useRunsStore.setState({ runs: [], loaded: false, selectedId: null, unseenFailed: [] });
  });
  afterEach(() => Reflect.deleteProperty(window, "__TAURI_INTERNALS__"));

  it("passes valid event payloads on and drops malformed ones, counting them", async () => {
    const { bindEvents, droppedPayloads } = await import("./ipc");
    for (const k of Object.keys(droppedPayloads)) Reflect.deleteProperty(droppedPayloads, k);
    await bindEvents();
    handlers.get("run://list")?.({ payload: [run] });
    expect(useRunsStore.getState().runs).toHaveLength(1);
    handlers.get("run://list")?.({ payload: [{ id: "missing-fields" }] });
    handlers.get("run://list")?.({ payload: "garbage" });
    expect(useRunsStore.getState().runs).toHaveLength(1); // unchanged
    expect(droppedPayloads["run://list"]).toBe(2);

    handlers.get("system://stats")?.({ payload: { cpu_pct: 1, mem_pct: 2, mem_used_gb: 3, net_mbps: 4 } });
    expect(useSystemStore.getState().cpu).toBe(1);
    handlers.get("system://stats")?.({ payload: { cpu_pct: "high" } });
    expect(useSystemStore.getState().cpu).toBe(1);
    expect(droppedPayloads["system://stats"]).toBe(1);
  });

  it("rejects a command whose answer has the wrong shape with bad_response", async () => {
    const { ipc } = await import("./ipc");
    invokeMock.mockResolvedValueOnce({ found: "yes" });
    await expect(ipc.envStatus()).rejects.toBe("bad_response");
    invokeMock.mockResolvedValueOnce(["F:/a", 7]);
    await expect(ipc.apiRoots()).rejects.toBe("bad_response");
    invokeMock.mockResolvedValueOnce({ found: true, has_token: true, path: "F:/x/.env" }); // an older backend
    await expect(ipc.envStatus()).rejects.toBe("bad_response");
    const env = { found: true, has_token: true, path: "F:/x/.env", api_base: "http://127.0.0.1:8000", api_source: "default" };
    invokeMock.mockResolvedValueOnce(env);
    await expect(ipc.envStatus()).resolves.toEqual(env);
  });

  it("passes Rust's own rejection (a reason code) through untouched", async () => {
    const { ipc } = await import("./ipc");
    invokeMock.mockRejectedValueOnce("unauthorized");
    await expect(ipc.connect("t")).rejects.toBe("unauthorized");
  });
});
