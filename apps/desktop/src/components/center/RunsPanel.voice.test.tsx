import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ipc } from "../../lib/ipc";
import { useVoiceStore } from "../../lib/speech";
import type { RunSummary } from "../../lib/types";
import { useRunsStore } from "../../store/useRunsStore";
import { RunsPanel } from "./RunsPanel";

const run = (id: string): RunSummary => ({
  id, skill_id: "project-status", status: "succeeded", error_type: null, input: { root: "F:/repo" },
  created_at: "2026-01-01T00:00:00Z", started_at: "2026-01-01T00:00:00Z", finished_at: "2026-01-01T00:01:05Z",
});

const spoken: string[] = [];
const synth = { speak: vi.fn((u: { text: string }) => spoken.push(u.text)), cancel: vi.fn(), getVoices: () => [] };

beforeEach(() => {
  spoken.length = 0;
  synth.speak.mockClear();
  synth.cancel.mockClear();
  useVoiceStore.setState({ autoRead: false, rate: 1, voice: "", speaking: false });
  useRunsStore.setState({ runs: [run("a")], selectedId: "a", unseenFailed: [], loaded: true });
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  vi.stubGlobal("SpeechSynthesisUtterance", class { rate = 1; voice = null; onend = null; onerror = null; constructor(public text: string) {} });
  vi.spyOn(ipc, "runReport").mockResolvedValue({ text: "# Status\nAll good. See `code`.", truncated: false });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, "speechSynthesis");
});

describe("reading a report aloud", () => {
  it("speaks the report on request, as plain text, and can be stopped", async () => {
    render(<RunsPanel />);
    fireEvent.click(await screen.findByRole("button", { name: "Read report aloud" }));
    expect(spoken).toEqual(["Status All good. See code."]);
    fireEvent.click(await screen.findByRole("button", { name: "Stop reading" }));
    expect(useVoiceStore.getState().speaking).toBe(false);
  });

  it("stays silent on its own unless 'read reports aloud' is on", async () => {
    render(<RunsPanel />);
    await screen.findByTestId("run-report");
    expect(spoken).toEqual([]);
  });

  it("reads a report once, as it arrives, when 'read reports aloud' is on", async () => {
    useVoiceStore.setState({ autoRead: true });
    render(<RunsPanel />);
    await screen.findByTestId("run-report");
    // The report is spoken from an effect that runs just after it renders: wait for it, don't race it.
    await waitFor(() => expect(spoken).toEqual(["Status All good. See code."]));
  });

  it("offers no speak button where speech is unavailable", async () => {
    Reflect.deleteProperty(window, "speechSynthesis");
    render(<RunsPanel />);
    await screen.findByTestId("run-report");
    expect(screen.queryByRole("button", { name: /aloud|Stop reading/ })).toBeNull();
  });
});
