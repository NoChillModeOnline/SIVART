import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RunsPanel, runDuration } from "../components/center/RunsPanel";
import { ProjectSetup } from "../components/left/ProjectSetup";
import { Toaster } from "../components/ui/toaster";
import { TopBar } from "../layouts/TopBar";
import { useAgentStore } from "../store/useAgentStore";
import { useProjectStore } from "../store/useProjectStore";
import { useRunsStore } from "../store/useRunsStore";
import { useToastStore } from "../store/useToastStore";
import { useUiStore } from "../store/useUiStore";
import { onRunList } from "./events";
import { ipc } from "./ipc";
import { isInside, projectChecks, refreshProject } from "./project";
import type { RunSummary } from "./types";

const run = (id: string, status: string, error: string | null = null): RunSummary => ({
  id, skill_id: "project-status", status, error_type: error, input: { root: "F:/repo" },
  created_at: "2026-01-01T00:00:00Z", started_at: "2026-01-01T00:00:00Z",
  finished_at: status === "running" ? null : "2026-01-01T00:01:05Z",
});

beforeEach(() => {
  useRunsStore.setState({ runs: [], selectedId: null, unseenFailed: [], loaded: false });
  useToastStore.setState({ toasts: [] });
  useUiStore.setState({ bottomTab: "terminal" });
  useProjectStore.setState({ apiRoots: null, desktopRoots: [] });
  useAgentStore.setState(useAgentStore.getInitialState(), true);
});

describe("isInside", () => {
  it.each([
    ["F:\\App Dev Workspace\\SIVART", "f:/app dev workspace", true],
    ["F:/repo/sub", "F:/repo/", true],
    ["F:/repo", "F:/repo", true],
    ["F:/repository", "F:/repo", false], // prefix is not containment
    ["/a/b", "/a/b/c", false],
    ["", "/a", false],
    ["/a", "", false],
    // Rust canonicalize() hands the UI Windows verbatim paths; they must still match plain ones.
    ["F:\\App Dev Workspace\\SIVART", "\\\\?\\F:\\App Dev Workspace", true],
    ["F:\\other", "\\\\?\\F:\\App Dev Workspace", false],
    ["\\\\server\\share\\proj", "\\\\?\\UNC\\server\\share", true],
  ])("%s in %s -> %s", (p, r, want) => expect(isInside(p, r)).toBe(want));
});

describe("projectChecks", () => {
  it("flags a folder outside the API's roots and one outside the desktop's", () => {
    const checks = projectChecks("F:/other", ["F:/repo"], ["F:/elsewhere"]);
    expect(checks.map((c) => c.ok)).toEqual([false, false]);
    expect(checks[0]?.text).toContain("REPO_ROOTS");
    expect(checks[1]?.text).toContain("SIVART_APPROVED_ROOTS");
  });
  it("passes when both allow it", () => {
    expect(projectChecks("F:/repo/x", ["F:/repo"], ["F:/repo"]).every((c) => c.ok)).toBe(true);
  });
  it("says what to do when the API allows no folders or is not connected", () => {
    expect(projectChecks("F:/r", [], ["F:/r"])[0]?.text).toContain("Set REPO_ROOTS");
    expect(projectChecks("F:/r", null, ["F:/r"])[0]?.text).toContain("Connect");
    expect(projectChecks("", null, [])).toEqual([{ ok: false, text: "No project chosen." }]);
  });
});

describe("an API without /roots", () => {
  it("is explained, and a folder can be typed instead", async () => {
    useProjectStore.setState({ apiRoots: null, apiRootsError: null, desktopRoots: [] });
    vi.spyOn(ipc, "apiRoots").mockRejectedValueOnce("not_found");
    await refreshProject();
    expect(useProjectStore.getState().apiRootsError).toBe("not_found");
    expect(projectChecks("F:/r", null, [], "not_found")[0]?.text).toContain("older than this app");

    useAgentStore.setState({ projectPath: "" });
    render(<ProjectSetup />);
    expect(screen.getByText(/No project chosen/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Project folder path"), { target: { value: " F:/typed " } });
    fireEvent.click(screen.getByRole("button", { name: "Use" }));
    expect(useAgentStore.getState().projectPath).toBe("F:/typed");
  });

  it("an answer clears the error", () => {
    useProjectStore.setState({ apiRootsError: "not_found" });
    useProjectStore.getState().setApiRoots(["F:/r"]);
    expect(useProjectStore.getState().apiRootsError).toBeNull();
  });
});

describe("refreshProject", () => {
  it("moves to the API's first folder when the project is outside every one", async () => {
    useAgentStore.setState({ projectPath: "/workspace/sivart" });
    vi.spyOn(ipc, "apiRoots").mockResolvedValueOnce(["F:/repo", "F:/two"]);
    await refreshProject();
    expect(useAgentStore.getState().projectPath).toBe("F:/repo");
    expect(useProjectStore.getState().apiRoots).toEqual(["F:/repo", "F:/two"]);
  });
  it("keeps a project that is already inside an API folder", async () => {
    useAgentStore.setState({ projectPath: "F:/two/sub" });
    vi.spyOn(ipc, "apiRoots").mockResolvedValueOnce(["F:/repo", "F:/two"]);
    await refreshProject();
    expect(useAgentStore.getState().projectPath).toBe("F:/two/sub");
  });
  it("leaves everything alone when the API cannot be asked", async () => {
    useAgentStore.setState({ projectPath: "F:/x" });
    vi.spyOn(ipc, "apiRoots").mockRejectedValueOnce("unreachable");
    await refreshProject();
    expect(useAgentStore.getState().projectPath).toBe("F:/x");
    expect(useProjectStore.getState().apiRoots).toBeNull();
  });
});

describe("project setup pane", () => {
  it("offers the API's folders and shows the failing check", () => {
    useAgentStore.setState({ projectPath: "F:/other" });
    useProjectStore.setState({ apiRoots: ["F:/repo"], desktopRoots: ["F:/repo"] });
    render(<ProjectSetup />);
    expect(screen.getByRole("option", { name: "F:/repo" })).toBeInTheDocument();
    expect(screen.getByText(/outside the API's REPO_ROOTS/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Project folder"), { target: { value: "F:/repo" } });
    expect(useAgentStore.getState().projectPath).toBe("F:/repo");
  });
});

describe("run notifications", () => {
  it("treats the first list as history: no toasts, no badge", () => {
    onRunList([run("a", "failed", "path_denied"), run("b", "succeeded")]);
    expect(useToastStore.getState().toasts).toHaveLength(0);
    expect(useRunsStore.getState().unseenFailed).toEqual([]);
  });

  it("toasts and badges a failure that appears later, once", () => {
    onRunList([]);
    onRunList([run("a", "running")]);
    onRunList([run("a", "failed", "path_denied")]);
    onRunList([run("a", "failed", "path_denied")]); // unchanged: no repeat
    const toasts = useToastStore.getState().toasts;
    expect(toasts).toHaveLength(1);
    expect(toasts[0]).toMatchObject({ tone: "fail" });
    expect(toasts[0]?.text).toContain("REPO_ROOTS");
    expect(useRunsStore.getState().unseenFailed).toEqual(["a"]);
  });

  it("still notifies for a run first seen already finished (it finished between polls)", () => {
    onRunList([]);
    onRunList([run("fast", "succeeded")]);
    expect(useToastStore.getState().toasts[0]).toMatchObject({ tone: "ok" });
  });

  it("the toast action opens the Runs tab on that run", () => {
    onRunList([]);
    onRunList([run("a", "failed", "timeout")]);
    useToastStore.getState().toasts[0]?.onAction?.();
    expect(useUiStore.getState().bottomTab).toBe("runs");
    expect(useRunsStore.getState().selectedId).toBe("a");
  });

  it("failure toasts stay; the top bar shows a failed count that clears when opened", () => {
    onRunList([]);
    onRunList([run("a", "failed", "timeout")]);
    render(
      <>
        <TopBar />
        <Toaster />
      </>,
    );
    expect(screen.getByRole("alert", { name: "" })).toHaveTextContent("timeout");
    fireEvent.click(screen.getByRole("button", { name: /1 failed runs/ }));
    expect(useUiStore.getState().bottomTab).toBe("runs");
    expect(useRunsStore.getState().unseenFailed).toEqual([]);
  });
});

describe("runs panel", () => {
  it("shows the report as plain text, never HTML", async () => {
    useRunsStore.setState({ runs: [run("a", "succeeded")], selectedId: "a", loaded: true });
    vi.spyOn(ipc, "runReport").mockResolvedValueOnce({ text: "# Status\n<img src=x onerror=alert(1)>", truncated: false });
    render(<RunsPanel />);
    const pre = await screen.findByTestId("run-report");
    expect(pre.textContent).toContain("<img src=x onerror=alert(1)>");
    expect(pre.querySelector("img")).toBeNull();
  });

  it("explains a failed run and retries it with the same input", async () => {
    useRunsStore.setState({ runs: [run("a", "failed", "path_denied")], selectedId: "a", loaded: true });
    vi.spyOn(ipc, "runReport").mockResolvedValue({ text: null, truncated: false });
    const spawn = vi.spyOn(ipc, "spawnSubagent").mockResolvedValueOnce({ run_id: "newrun123456", status: "queued" });
    render(<RunsPanel />);
    expect(screen.getByRole("alert")).toHaveTextContent("outside the API's REPO_ROOTS");
    fireEvent.click(screen.getByRole("button", { name: "Retry run" }));
    await waitFor(() => expect(spawn).toHaveBeenCalledWith({ skill_id: "project-status", input: { root: "F:/repo" } }));
    expect(useToastStore.getState().toasts[0]?.text).toContain("Retrying");
  });

  it("says so when there are no runs, and notes the report is pending for an active run", () => {
    const { unmount } = render(<RunsPanel />);
    expect(screen.getByText(/No runs yet/)).toBeInTheDocument();
    unmount();
    useRunsStore.setState({ runs: [run("a", "running")], selectedId: "a", loaded: true });
    render(<RunsPanel />);
    expect(screen.getByText(/report appears when it finishes/)).toBeInTheDocument();
  });

  it("formats durations", () => {
    expect(runDuration(run("a", "succeeded"))).toBe("1m 05s");
    expect(runDuration({ ...run("a", "queued"), started_at: null })).toBe("–");
  });
});
