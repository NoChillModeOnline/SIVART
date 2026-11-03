import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { parseWidget } from "../components/center/ArtifactCanvas";
import { ApprovalModal } from "../components/hitl/ApprovalModal";
import { createDoubleTap, haltAll } from "./halt";
import { onStateTransition } from "./events";
import { ipc } from "./ipc";
import { runningCount, useAgentStore } from "../store/useAgentStore";
import { canBypass, useApprovalStore } from "../store/useApprovalStore";
import { initialEdges, initialNodes, usePipelineStore } from "../store/usePipelineStore";
import { drainChunks, pushChunk, resetTerminalQueue } from "../store/useTerminalStore";

beforeEach(() => {
  useAgentStore.setState(useAgentStore.getInitialState(), true);
  usePipelineStore.setState({ nodes: initialNodes(), edges: initialEdges() });
  useApprovalStore.setState({ queue: [], trustedKinds: [] });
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
  it("completes earlier stages and flows data out of the running node", () => {
    onStateTransition({ run_id: "r", stage: "WORKER", status: "running", at: "" });
    const { nodes, edges } = usePipelineStore.getState();
    expect(nodes.find((n) => n.id === "scanner")?.data.status).toBe("completed");
    expect(nodes.find((n) => n.id === "worker")?.data.status).toBe("running");
    expect(edges.find((e) => e.source === "worker")?.data?.flowing).toBe(true);
    expect(edges.find((e) => e.source === "scanner")?.data?.flowing).toBe(false);
    expect(useAgentStore.getState().stage).toBe("WORKER");
  });
});

describe("terminal queue", () => {
  it("buffers chunks outside React state and drains once", () => {
    pushChunk({ stream: "stdout", text: "a" });
    pushChunk({ stream: "stderr", text: "b" });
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

describe("approval modal", () => {
  const critical = {
    id: "a1", kind: "shell" as const, risk: "critical" as const, title: "rm", body: "rm -rf <b>x</b>",
  };

  it("never allows bypass above low risk", () => {
    expect(canBypass(critical)).toBe(false);
    expect(canBypass({ ...critical, risk: "medium" })).toBe(false);
    expect(canBypass({ ...critical, risk: "low" })).toBe(true);
  });

  it("shows the exact body as text, not HTML, and disables the toggle", () => {
    useApprovalStore.getState().enqueue(critical);
    render(<ApprovalModal />);
    expect(screen.getByTestId("approval-body").textContent).toBe("rm -rf <b>x</b>");
    expect(screen.getByTestId("approval-body").querySelector("b")).toBeNull();
    expect(screen.getByTestId("risk-grade")).toHaveTextContent("critical");
    expect(screen.getByRole("switch")).toBeDisabled();
  });

  it("keeps the request pending when the decision fails to send", async () => {
    useApprovalStore.getState().enqueue(critical);
    vi.spyOn(ipc, "decideApproval").mockRejectedValueOnce(new Error("x"));
    render(<ApprovalModal />);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await screen.findByRole("alert");
    expect(useApprovalStore.getState().queue).toHaveLength(1);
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
