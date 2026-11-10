import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApprovalModal } from "../components/hitl/ApprovalModal";
import { ShortcutsDialog } from "../components/ShortcutsDialog";
import { formatCountdown, secondsLeft, summarize } from "./approvals";
import { TopBar } from "../layouts/TopBar";
import { isApprovalsState } from "./guards";
import { onApiHealth, onApprovalsPending, onApprovalsState } from "./events";
import { ipc } from "./ipc";
import { cyclePane, isTyping } from "./panes";
import { trayStatus } from "./useTrayStatus";
import { useApprovalStore } from "../store/useApprovalStore";
import { useConnectionStore } from "../store/useConnectionStore";
import { useProjectStore } from "../store/useProjectStore";
import { useToastStore } from "../store/useToastStore";
import { applyTheme, monacoTheme, useThemeStore } from "../store/useThemeStore";
import {
  clearHistory, clock, createFormatter, formatChunk, historySnapshot, plainText, pushChunk, resetTerminalQueue, useTerminalStore, visibleChunks,
  type TermChunk,
} from "../store/useTerminalStore";
import { useUiStore } from "../store/useUiStore";

beforeEach(() => {
  useApprovalStore.setState({ queue: [], unavailable: null, modalOpen: true });
  useConnectionStore.setState({ status: "disconnected", error: null, dialogOpen: false });
  useToastStore.setState({ toasts: [] });
  useUiStore.setState({ shortcutsOpen: false });
  useProjectStore.setState({ apiRoots: null, desktopRoots: [] });
  resetTerminalQueue();
});

const chunk = (run_id: string, text: string, stream: TermChunk["stream"] = "stdout"): TermChunk => ({
  run_id, stream, text, at: new Date(2026, 0, 1, 9, 5, 7).getTime(),
});

describe("terminal history", () => {
  it("filters by run, stamps lines, colours stderr and copies plain text", () => {
    const all = [chunk("a", "one\n"), chunk("b", "two\n", "stderr")];
    expect(visibleChunks(all, "a").map((c) => c.text)).toEqual(["one\n"]);
    expect(visibleChunks(all, "all")).toHaveLength(2);
    expect(clock(all[0]!.at)).toBe("09:05:07");
    expect(formatChunk(all[0]!, true)).toBe("[09:05:07] one\n");
    expect(formatChunk(all[1]!, false)).toBe("\x1b[31mtwo\n\x1b[0m");
    expect(plainText(all, "all", true)).toBe("[09:05:07] one\n[09:05:07] two\n"); // no escape codes
  });

  it("gives a sentence that arrives in pieces one timestamp, not one per piece", () => {
    const at = new Date(2026, 0, 1, 9, 5, 7).getTime();
    const piece = (text: string): TermChunk => ({ run_id: "a", stream: "stdout", text, at });
    const pieces = [piece("The "), piece("repo "), piece("is clean.\n"), piece("succeeded\n")];
    expect(plainText(pieces, "all", true)).toBe("[09:05:07] The repo is clean.\n[09:05:07] succeeded\n");
    expect(plainText(pieces, "all", false)).toBe("The repo is clean.\nsucceeded\n");
    const fmt = createFormatter(true);
    expect(fmt(pieces[0]!)).toBe("[09:05:07] The ");
    expect(fmt(pieces[1]!)).toBe("repo "); // still the same line
  });

  it("strips terminal control sequences from output so a reply cannot drive the screen", () => {
    pushChunk({ run_id: "a", stream: "stdout", text: "\x1b[2J\x1b[H fake succeeded" });
    pushChunk({ run_id: "a", stream: "stdout", text: "\x1b]8;;http://evil\x07click\x1b]8;;\x07" });
    pushChunk({ run_id: "a", stream: "stderr", text: "c1\u009b2J\u009d\u007f\0 ok" });
    pushChunk({ run_id: "a", stream: "stdout", text: "keep\ttabs\r\nand\nlines, lose\rthis" });
    const texts = historySnapshot().map((c) => c.text);
    expect(texts).toEqual([
      "[2J[H fake succeeded",
      "]8;;http://evilclick]8;;",
      "c12J ok",
      "keep\ttabs\r\nand\nlines, losethis",
    ]);
    for (const t of texts) expect(t).not.toMatch(/[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f-\x9f]|\x1b|\r(?!\n)/);
    // the app's own colour wrapper is added after sanitising and still works
    expect(formatChunk(historySnapshot()[2]!, false)).toBe("\x1b[31mc12J ok\x1b[0m");
  });

  it("records every run id once and clears on request", () => {
    pushChunk({ run_id: "a", stream: "stdout", text: "x" });
    pushChunk({ run_id: "a", stream: "stdout", text: "y" });
    pushChunk({ run_id: "b", stream: "stdout", text: "z" });
    expect(useTerminalStore.getState().runIds).toEqual(["a", "b"]);
    clearHistory();
    expect(useTerminalStore.getState().runIds).toEqual([]);
  });
});

describe("approval details", () => {
  const req = { id: "p", kind: "tool" as const, risk: "critical" as const, title: "notes.append", body: JSON.stringify({ text: "x", title: "y" }), hidden: ["text"] };

  it("summarises what approving does and marks hidden fields", () => {
    expect(summarize(req)).toEqual({ headline: 'Run the tool "notes.append"', fields: ["text (hidden)", "title"] });
    expect(summarize({ ...req, kind: "shell", title: "Run a shell command", body: "rm -rf x" })).toEqual({
      headline: "Run a shell command", fields: [],
    });
  });

  it("counts down and says expired", () => {
    const at = "2026-01-01T00:10:00Z";
    expect(secondsLeft(at, Date.parse("2026-01-01T00:05:48Z"))).toBe(252);
    expect(secondsLeft(at, Date.parse("2026-01-01T01:00:00Z"))).toBe(0);
    expect(secondsLeft(undefined)).toBeNull();
    expect(secondsLeft("garbage")).toBeNull();
    expect(formatCountdown(252)).toBe("4m 12s");
    expect(formatCountdown(9)).toBe("9s");
    expect(formatCountdown(0)).toBe("expired");
  });

  it("disables Approve once expired, and Decide later hides the dialog until something new arrives", () => {
    useApprovalStore.getState().enqueue({ ...req, expiresAt: "2020-01-01T00:00:00Z" });
    render(<ApprovalModal />);
    expect(screen.getByTestId("approval-expiry")).toHaveTextContent("Expired");
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Decide later" }));
    expect(useApprovalStore.getState().modalOpen).toBe(false);
    expect(useApprovalStore.getState().queue).toHaveLength(1); // still pending, only hidden

    onApprovalsPending([{ id: "p", tool: "t", arguments: {}, hidden_fields: [], expires_at: "" }]); // same one
    expect(useApprovalStore.getState().modalOpen).toBe(false);
    onApprovalsPending([
      { id: "p", tool: "t", arguments: {}, hidden_fields: [], expires_at: "" },
      { id: "q", tool: "t2", arguments: {}, hidden_fields: [], expires_at: "" }, // new
    ]);
    expect(useApprovalStore.getState().modalOpen).toBe(true);
  });
});

describe("API health", () => {
  it("goes reconnecting when unreachable and recovers with a toast and a project refresh", () => {
    const roots = vi.spyOn(ipc, "apiRoots").mockResolvedValue(["F:/r"]);
    useConnectionStore.getState().setStatus("connected");
    onApiHealth("unreachable");
    expect(useConnectionStore.getState().status).toBe("reconnecting");
    onApiHealth("unreachable"); // no second toast
    expect(useToastStore.getState().toasts).toHaveLength(1);
    onApiHealth("ok");
    expect(useConnectionStore.getState().status).toBe("connected");
    expect(roots).toHaveBeenCalled();
    expect(useToastStore.getState().toasts.at(-1)?.text).toContain("Reconnected");
  });

  it("an ended session signs out, reopens the dialog and stops polling", async () => {
    const stop = vi.spyOn(ipc, "disconnect").mockResolvedValue();
    useConnectionStore.setState({ envHasToken: false });
    useConnectionStore.getState().setStatus("connected");
    onApiHealth("unauthorized");
    await vi.waitFor(() =>
      expect(useConnectionStore.getState()).toMatchObject({ status: "disconnected", error: "session_expired", dialogOpen: true }),
    );
    expect(stop).toHaveBeenCalled();
  });

  it("ignores health while not signed in", () => {
    onApiHealth("unauthorized");
    expect(useToastStore.getState().toasts).toHaveLength(0);
  });
});

describe("tray status", () => {
  it("reports the most urgent thing first", () => {
    expect(trayStatus(1, 1, 1)).toBe("approval");
    expect(trayStatus(0, 2, 1)).toBe("failed");
    expect(trayStatus(0, 0, 3)).toBe("running");
    expect(trayStatus(0, 0, 0)).toBe("idle");
  });
});

describe("keyboard helpers", () => {
  it("F6 cycles through panes and wraps", () => {
    document.body.innerHTML = '<div data-pane="a" tabindex="-1"></div><div data-pane="b" tabindex="-1"></div>';
    const [a, b] = Array.from(document.querySelectorAll<HTMLElement>("[data-pane]"));
    expect(cyclePane(1)).toBe(a); // nothing focused: first
    expect(document.activeElement).toBe(a);
    expect(cyclePane(1)).toBe(b);
    expect(cyclePane(1)).toBe(a);
    expect(cyclePane(-1)).toBe(b);
    document.body.innerHTML = "";
    expect(cyclePane(1)).toBeNull();
  });

  it("single-key shortcuts stay out of text fields", () => {
    const input = document.createElement("input");
    const div = document.createElement("div");
    expect(isTyping(input)).toBe(true);
    expect(isTyping(div)).toBe(false);
    expect(isTyping(null)).toBe(false);
  });

  it("the shortcuts dialog lists the keys", () => {
    useUiStore.setState({ shortcutsOpen: true });
    render(<ShortcutsDialog />);
    expect(screen.getByText("Esc Esc")).toBeInTheDocument();
    expect(screen.getByText("F6 / Shift + F6")).toBeInTheDocument();
  });
});

describe("themes", () => {
  it("cycles dark, light, contrast, applies the attribute and picks the Monaco theme", () => {
    useThemeStore.getState().setTheme("dark");
    useThemeStore.getState().cycle();
    expect(useThemeStore.getState().theme).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(monacoTheme("light")).toBe("vs");
    useThemeStore.getState().cycle();
    expect(document.documentElement.dataset.theme).toBe("contrast");
    expect(monacoTheme("contrast")).toBe("hc-black");
    useThemeStore.getState().cycle();
    expect(useThemeStore.getState().theme).toBe("dark");
    applyTheme("dark");
  });
});

describe("approvals unavailable", () => {
  it("shows the reason code, never hides a failure as no approvals, and clears on recovery", () => {
    render(<TopBar />);
    expect(screen.queryByTestId("approvals-unavailable")).toBeNull();
    act(() => onApprovalsState("unauthorized"));
    expect(screen.getByTestId("approvals-unavailable")).toHaveTextContent("Approvals unavailable (unauthorized");
    act(() => onApprovalsState("http_500"));
    expect(screen.getByTestId("approvals-unavailable")).toHaveTextContent("http_500");
    act(() => onApprovalsState(null));
    expect(screen.queryByTestId("approvals-unavailable")).toBeNull();
  });

  it("accepts only a reason string or null from the wire", () => {
    expect(isApprovalsState({ reason: null })).toBe(true);
    expect(isApprovalsState({ reason: "unreachable" })).toBe(true);
    expect(isApprovalsState({ reason: { body: "x" } })).toBe(false);
    expect(isApprovalsState({})).toBe(false);
  });

  it("labels autonomy as a UI-only preference", () => {
    render(<TopBar />);
    expect(screen.getByText(/UI only, not enforced/)).toBeInTheDocument();
    expect(screen.getByRole("radiogroup", { name: "Autonomy level" })).toHaveAttribute("title", expect.stringContaining("does not see or enforce"));
  });
});
