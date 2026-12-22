import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectDialog } from "../components/ConnectDialog";
import { fieldsFor, RunDialog } from "../components/RunDialog";
import { TopBar } from "../layouts/TopBar";
import { LeftPane } from "../components/left/LeftPane";
import { useToolStore } from "../store/useToolStore";
import { useUiStore } from "../store/useUiStore";
import { useConnectionStore } from "../store/useConnectionStore";
import { parseWidget } from "../components/center/ArtifactCanvas";
import { ApprovalModal } from "../components/hitl/ApprovalModal";
import { createDoubleTap, emergencyHalt, haltAll } from "./halt";
import { DiffView } from "../components/center/DiffView";
import { onApprovalsPending, onStateTransition } from "./events";
import { ipc } from "./ipc";
import { runningCount, useAgentStore } from "../store/useAgentStore";
import { useApprovalStore } from "../store/useApprovalStore";
import { useRunsStore } from "../store/useRunsStore";
import { initialEdges, initialNodes, usePipelineStore } from "../store/usePipelineStore";
import { drainChunks, pushChunk, resetTerminalQueue } from "../store/useTerminalStore";

// Monaco needs a real browser (matchMedia, workers); the diff view's own logic is what's under test.
vi.mock("@monaco-editor/react", () => ({
  DiffEditor: ({ modified }: { modified: string }) => <pre data-testid="diff-modified">{modified}</pre>,
  loader: { config: () => undefined },
}));
vi.mock("./monaco", () => ({}));

beforeEach(() => {
  useAgentStore.setState(useAgentStore.getInitialState(), true);
  usePipelineStore.setState({ nodes: initialNodes(), edges: initialEdges() });
  useRunsStore.setState({ runs: [], selectedId: null, unseenFailed: [], loaded: false, listError: null });
  useApprovalStore.setState({ queue: [], unavailable: null });
  resetTerminalQueue();
});

describe("double-escape", () => {
  it("fires only for two presses inside the window", () => {
    const fired = vi.fn();
    const tap = createDoubleTap(400, fired);
    tap(1000);
    tap(1600); // too slow: counts as a first press
    expect(fired).not.toHaveBeenCalled();
    tap(1800);
    expect(fired).toHaveBeenCalledTimes(1);
    tap(1900); // a third press starts over
    expect(fired).toHaveBeenCalledTimes(1);
  });
});

describe("halt", () => {
  it("marks running sub-agents failed even when the backend is down", async () => {
    useAgentStore.getState().upsertSubAgent({
      runId: "r1", task: "t", startedAt: 0, pid: null, progress: 0.2, status: "running",
    });
    vi.spyOn(ipc, "haltAllAgents").mockRejectedValueOnce(new Error("x"));
    expect(await haltAll()).toBe(false);
    expect(useAgentStore.getState().halted).toBe(true);
    expect(runningCount(useAgentStore.getState())).toBe(0);
  });
});

describe("context pane", () => {
  beforeEach(() => useToolStore.setState({ manifest: null, manifestError: null, servers: {} }));

  it("says why the folder could not be read instead of calling every file missing", async () => {
    useAgentStore.setState({ projectPath: "F:/repo" });
    vi.spyOn(ipc, "readProjectContext").mockRejectedValueOnce("path_denied");
    render(<LeftPane />);
    expect(await screen.findByRole("alert")).toHaveTextContent("SIVART_APPROVED_ROOTS");
    expect(screen.queryByText("missing")).toBeNull();
    expect(screen.queryByText("not found")).toBeNull();
  });

  it("distinguishes present files from ones not found in a readable folder", async () => {
    useAgentStore.setState({ projectPath: "F:/repo" });
    vi.spyOn(ipc, "readProjectContext").mockResolvedValueOnce({
      root: "F:/repo",
      files: [
        { name: "CLAUDE.md", present: true, size_bytes: 400, est_tokens: 100 },
        { name: "ARCHITECTURE.md", present: false, size_bytes: 0, est_tokens: 0 },
        { name: "GEMINI.md", present: false, size_bytes: 0, est_tokens: 0 },
      ],
    });
    render(<LeftPane />);
    expect(await screen.findByText("~100 tok")).toBeInTheDocument();
    expect(screen.getAllByText("not found")).toHaveLength(2);
  });
});

describe("repo origin", () => {
  it("is shown as copyable text, never a link", () => {
    useToolStore.setState({ manifest: { root: "r", origin: "https://github.com/o/r", files: [] } });
    render(<TopBar />);
    const box = screen.getByTestId("repo-origin");
    expect(box).toHaveTextContent("github.com/o/r");
    expect(box.querySelector("a")).toBeNull();
    expect(screen.getByRole("button", { name: "Copy repository URL" })).toBeInTheDocument();
  });

  it("is absent when the project has no usable origin", () => {
    useToolStore.setState({ manifest: { root: "r", origin: null, files: [] } });
    render(<TopBar />);
    expect(screen.queryByTestId("repo-origin")).toBeNull();
  });
});

describe("run dialog", () => {
  const schema = {
    properties: { path: { type: "string", title: "Repository path" }, verbose: { type: "boolean" }, depth: { type: "integer" } },
    required: ["path"],
  };
  beforeEach(() => {
    useToolStore.setState({
      servers: { "sivart-api": { server: "sivart-api", connected: true, latency_ms: 1, tools: [{ name: "project-status", description: "d", schema }] } },
    });
    useUiStore.setState({ runDialogOpen: true });
  });

  it("builds fields from the schema and flags required ones", () => {
    expect(fieldsFor(schema)).toEqual([
      { name: "path", type: "string", title: "Repository path", required: true },
      { name: "verbose", type: "boolean", title: "verbose", required: false },
      { name: "depth", type: "number", title: "depth", required: false },
    ]);
    expect(fieldsFor(null)).toEqual([]);
  });

  it("starts the skill with typed input, prefilled path, and follows the chosen path", async () => {
    const spawn = vi.spyOn(ipc, "spawnSubagent").mockResolvedValueOnce({ run_id: "abcdef1234", status: "queued" });
    render(<RunDialog />);
    fireEvent.change(screen.getByLabelText("Repository path"), { target: { value: "F:/repo" } });
    fireEvent.change(screen.getByLabelText("depth"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: /Run$/ }));
    await waitFor(() => expect(useUiStore.getState().runDialogOpen).toBe(false));
    expect(spawn).toHaveBeenCalledWith({ skill_id: "project-status", input: { path: "F:/repo", verbose: false, depth: 3 } });
    expect(useAgentStore.getState().projectPath).toBe("F:/repo");
  });

  it("blocks an empty required field without calling the API", async () => {
    const spawn = vi.spyOn(ipc, "spawnSubagent");
    useAgentStore.setState({ projectPath: "" });
    render(<RunDialog />);
    fireEvent.click(screen.getByRole("button", { name: /Run$/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Repository path is required.");
    expect(spawn).not.toHaveBeenCalled();
  });

  it("maps backend reason codes to fixed text", async () => {
    vi.spyOn(ipc, "spawnSubagent").mockRejectedValueOnce("invalid_input");
    useAgentStore.setState({ projectPath: "F:/repo" }); // prefilled into the path field
    render(<RunDialog />);
    fireEvent.click(screen.getByRole("button", { name: /Run$/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The skill rejected that input.");
    expect(useUiStore.getState().runDialogOpen).toBe(true);
  });
});

describe("emergency halt", () => {
  it("halts and drops to disconnected even when the backend call fails", async () => {
    useConnectionStore.getState().setStatus("connected");
    useAgentStore.getState().upsertSubAgent({
      runId: "r1", task: "t", startedAt: 0, pid: null, progress: 0, status: "running",
    });
    vi.spyOn(ipc, "emergencyHalt").mockRejectedValueOnce(new Error("x"));
    expect(await emergencyHalt()).toBe(false);
    expect(useConnectionStore.getState().status).toBe("disconnected");
    expect(runningCount(useAgentStore.getState())).toBe(0);
  });
});

describe("failed halt warning", () => {
  it("hangs below the header instead of being squeezed inside it", async () => {
    vi.spyOn(ipc, "haltAllAgents").mockRejectedValueOnce(new Error("x"));
    render(<TopBar />);
    fireEvent.click(screen.getByRole("button", { name: "Halt all runs" }));
    const warning = await screen.findByText(/runs may still be going/);
    expect(warning).toHaveClass("absolute", "top-full", "whitespace-nowrap");
  });
});

describe("chart widget", () => {
  const chart = { type: "chart", title: "t", variant: "line", labels: ["a"], series: [{ label: "s", points: [1, 2] }] };
  it("accepts numeric series", () => expect(parseWidget(chart)).not.toBeNull());
  it.each([
    { ...chart, variant: "pie" },
    { ...chart, series: [{ label: "s", points: ["1"] }] },
    { ...chart, series: [{ label: "s", points: [Number.NaN] }] },
  ])("rejects %j", (bad) => expect(parseWidget(bad)).toBeNull());
});

describe("checkpoints", () => {
  it("rewind drops later checkpoints and restores counters", () => {
    const s = useAgentStore.getState();
    s.addUsage(1000, 0.1);
    s.pushCheckpoint("a");
    s.addUsage(5000, 0.5);
    s.pushCheckpoint("b");
    const first = useAgentStore.getState().checkpoints[0];
    expect(first).toBeDefined();
    useAgentStore.getState().rewindTo(first!.id);
    const after = useAgentStore.getState();
    expect(after.checkpoints).toHaveLength(1);
    expect(after.tokensUsed).toBe(1000);
  });

  it("ignores an unknown checkpoint id", () => {
    useAgentStore.getState().pushCheckpoint("a");
    useAgentStore.getState().rewindTo(9999);
    expect(useAgentStore.getState().checkpoints).toHaveLength(1);
  });
});

describe("state transitions", () => {
  it("track the stage and the run, and leave the pipeline's colours to the run list", () => {
    onStateTransition({ run_id: "r", stage: "WORKER", status: "running", at: "" });

    expect(useAgentStore.getState().stage).toBe("WORKER");
    expect(useAgentStore.getState().subAgents["r"]).toMatchObject({ status: "running" });
    // The old behaviour painted stages from each event, so colour built up across runs. Now only
    // the run list draws them (see stages.test.ts), so an event alone changes none of them.
    const statuses = usePipelineStore.getState().nodes.map((n) => n.data.status);
    expect(statuses).toEqual(["idle", "idle", "idle", "idle"]);
  });
});

describe("failed runs on the DAG", () => {
  const failed = {
    id: "r9", skill_id: "project-status", status: "failed", error_type: "TimeoutError", input: {},
    created_at: "", started_at: null, finished_at: null,
  };

  it("shows the failure reason on the node and finishes the earlier stages, from the run list", () => {
    useRunsStore.getState().setRuns([failed]);

    const nodes = usePipelineStore.getState().nodes;
    expect(nodes.find((n) => n.id === "scanner")?.data.status).toBe("completed");
    expect(nodes.find((n) => n.id === "worker")?.data.status).toBe("failed");
    expect(nodes.find((n) => n.id === "worker")?.data.note).toBe("TimeoutError");
  });

  it("tracks the failed run as a sub-agent card", () => {
    onStateTransition({ run_id: "r9", skill_id: "project-status", detail: "TimeoutError", stage: "WORKER", status: "failed", at: "" });

    expect(useAgentStore.getState().subAgents["r9"]).toMatchObject({ task: "project-status", status: "failed" });
  });

  it("clears the note when the next run is shown", () => {
    useRunsStore.getState().setRuns([failed]);
    useRunsStore.getState().setRuns([{ ...failed, id: "next", status: "running", error_type: null }, failed]);

    expect(usePipelineStore.getState().nodes.find((n) => n.id === "worker")?.data.note).toBeNull();
  });

  it("do not turn a run that is only waiting for a worker into a running sub-agent or worker thread", () => {
    onStateTransition({ run_id: "waiting", skill_id: "project-status", stage: "SCANNER", status: "queued", at: "" });

    expect(useAgentStore.getState().subAgents["waiting"]).toBeUndefined();
    expect(runningCount(useAgentStore.getState())).toBe(0);
    const worker = usePipelineStore.getState().nodes.find((n) => n.id === "worker");
    expect(worker?.type === "worker" && worker.data.threads).toEqual([]);

    // Once a worker takes it, it is tracked like any other run.
    onStateTransition({ run_id: "waiting", skill_id: "project-status", stage: "WORKER", status: "running", at: "" });
    expect(useAgentStore.getState().subAgents["waiting"]).toMatchObject({ status: "running" });
  });

  it("lists running runs as worker threads", () => {
    onStateTransition({ run_id: "r1", skill_id: "a", stage: "WORKER", status: "running", at: "" });
    const worker = usePipelineStore.getState().nodes.find((n) => n.id === "worker");
    expect(worker?.type === "worker" && worker.data.threads.map((t) => t.label)).toEqual(["a"]);
  });
});

describe("real approvals", () => {
  const pending = { id: "p1", tool: "notes.append", arguments: { text: "[redacted]" }, hidden_fields: ["text"], expires_at: "" };

  it("are graded critical so they always prompt", () => {
    onApprovalsPending([pending]);
    const item = useApprovalStore.getState().queue[0];
    expect(item).toMatchObject({ id: "p1", risk: "critical", kind: "tool", hidden: ["text"] });
  });

  it("drop away when the API no longer lists them", () => {
    onApprovalsPending([pending]);
    onApprovalsPending([]);
    expect(useApprovalStore.getState().queue).toHaveLength(0);
  });

  it("can be approved from the diff view, which calls the API and clears the item", async () => {
    onApprovalsPending([pending]);
    const decide = vi.spyOn(ipc, "decideApproval").mockResolvedValueOnce();
    render(<DiffView />);
    fireEvent.click(screen.getByRole("button", { name: /Approve Diff/ }));
    await waitFor(() => expect(useApprovalStore.getState().queue).toHaveLength(0));
    expect(decide).toHaveBeenCalledWith("p1", true);
  });

  it("stay pending and say so when the decision cannot be sent", async () => {
    onApprovalsPending([pending]);
    vi.spyOn(ipc, "decideApproval").mockRejectedValueOnce("unreachable");
    render(<DiffView />);
    fireEvent.click(screen.getByRole("button", { name: /Reject/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be sent");
    expect(useApprovalStore.getState().queue).toHaveLength(1);
  });
});

describe("terminal queue", () => {
  it("buffers chunks outside React state and drains once", () => {
    pushChunk({ run_id: "r", stream: "stdout", text: "a" });
    pushChunk({ run_id: "r", stream: "stderr", text: "b" });
    expect(drainChunks().map((c) => c.text)).toEqual(["a", "b"]);
    expect(drainChunks()).toEqual([]);
  });
});

describe("generative widgets", () => {
  it("accepts well-formed widgets", () => {
    expect(parseWidget({ type: "table", title: "t", columns: ["a"], rows: [["1"]] })).not.toBeNull();
  });
  it.each([
    null,
    "<script>alert(1)</script>",
    { type: "html", title: "x", html: "<img onerror=x>" },
    { type: "table", title: "t", columns: ["a"], rows: [[1]] },
    { type: "form", title: "t", fields: [{ name: "n", label: "l", kind: "file" }] },
  ])("rejects %j", (bad) => {
    expect(parseWidget(bad)).toBeNull();
  });
});

describe("connect dialog", () => {
  beforeEach(() => {
    vi.stubGlobal("__TAURI_INTERNALS__", {});
    Object.defineProperty(window, "__TAURI_INTERNALS__", { value: {}, configurable: true });
    useConnectionStore.setState({ status: "disconnected", error: null });
  });
  afterEach(() => {
    Reflect.deleteProperty(window, "__TAURI_INTERNALS__");
    vi.unstubAllGlobals();
  });

  it("sends the token once, clears the field and closes on success", async () => {
    const connect = vi.spyOn(ipc, "connect").mockResolvedValueOnce();
    const onOpenChange = vi.fn();
    render(<ConnectDialog open onOpenChange={onOpenChange} />);
    const input = screen.getByLabelText("Owner token");
    fireEvent.change(input, { target: { value: " secret-token " } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(useConnectionStore.getState().status).toBe("connected"));
    expect(connect).toHaveBeenCalledWith("secret-token");
    expect(input).toHaveValue("");
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("shows a fixed message for a rejected token and never echoes the error text", async () => {
    vi.spyOn(ipc, "connect").mockRejectedValueOnce("unauthorized");
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Owner token"), { target: { value: "bad" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Token rejected.");
    expect(useConnectionStore.getState().status).toBe("disconnected");
  });

  it("falls back to a generic message for unknown codes", async () => {
    vi.spyOn(ipc, "connect").mockRejectedValueOnce("<script>x</script>");
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Owner token"), { target: { value: "t" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not connect.");
  });

  it("is disabled in a plain browser", () => {
    Reflect.deleteProperty(window, "__TAURI_INTERNALS__");
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    expect(screen.getByLabelText("Owner token")).toBeDisabled();
  });
});

describe("approval modal", () => {
  const critical = {
    id: "a1", kind: "shell" as const, risk: "critical" as const, title: "rm", body: "rm -rf <b>x</b>",
  };

  it("shows the exact body as text, not HTML, and has no dead trust switch", () => {
    useApprovalStore.getState().enqueue(critical);
    render(<ApprovalModal />);
    expect(screen.getByTestId("approval-body").textContent).toBe("rm -rf <b>x</b>");
    expect(screen.getByTestId("approval-body").querySelector("b")).toBeNull();
    expect(screen.getByTestId("risk-grade")).toHaveTextContent("critical");
    expect(screen.queryByRole("switch")).toBeNull(); // the old "skip prompts" switch did nothing
  });

  it("keeps the request pending when the decision fails to send", async () => {
    useApprovalStore.getState().enqueue(critical);
    vi.spyOn(ipc, "decideApproval").mockRejectedValueOnce(new Error("x"));
    render(<ApprovalModal />);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await screen.findByRole("alert");
    expect(useApprovalStore.getState().queue).toHaveLength(1);
  });

  it("sends one decision when the buttons are clicked twice while the first is in flight", async () => {
    useApprovalStore.getState().enqueue(critical);
    let done: () => void = () => undefined;
    const decide = vi.spyOn(ipc, "decideApproval").mockReturnValue(new Promise<void>((r) => (done = r)));
    render(<ApprovalModal />);
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(screen.getByRole("button", { name: "Deny" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
    expect(decide).toHaveBeenCalledTimes(1);
    done();
    await waitFor(() => expect(useApprovalStore.getState().queue).toHaveLength(0));
  });

  it("does not show the failure of one request on the next", async () => {
    useApprovalStore.getState().enqueue(critical);
    vi.spyOn(ipc, "decideApproval").mockRejectedValueOnce(new Error("x"));
    render(<ApprovalModal />);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await screen.findByRole("alert");
    expect(screen.getByRole("button", { name: "Approve" })).not.toBeDisabled(); // can retry
    act(() => {
      useApprovalStore.getState().resolve("a1");
      useApprovalStore.getState().enqueue({ ...critical, id: "a2" });
    });
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("removes the request once the decision is sent", async () => {
    useApprovalStore.getState().enqueue(critical);
    const decide = vi.spyOn(ipc, "decideApproval").mockResolvedValueOnce();
    render(<ApprovalModal />);
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    await waitFor(() => expect(useApprovalStore.getState().queue).toHaveLength(0));
    expect(decide).toHaveBeenCalledWith("a1", false);
  });
});
