import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import type { Run, RunEventView, Skill } from "../lib/types";
import { loginMessage } from "../pages/Login";
import { summariseUsage } from "../pages/Overview";
import { Skills } from "../pages/Skills";
import { FocusProvider } from "../state/focus";
import { toItems } from "./layout/EventPanel";
import { Sidebar } from "./layout/Sidebar";
import { SkipLink } from "./layout/SkipLink";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

const event = (
  seq: number,
  kind: RunEventView["kind"],
  payload: Record<string, unknown>,
  source: RunEventView["source"] = "system",
): RunEventView => ({ seq, kind, source, payload, at: "2026-01-01T00:00:00Z" });

describe("Sidebar", () => {
  it("links the built pages and lists the rest under Planned without linking them", () => {
    render(
      <MemoryRouter>
        <Sidebar collapsed={false} />
      </MemoryRouter>,
    );
    for (const name of ["Overview", "Command", "Workflows", "Skills", "Runs", "Approvals", "Integrations"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
    for (const name of ["Projects", "Automations", "Memory", "Research", "Content", "Settings"]) {
      expect(screen.queryByRole("link", { name: new RegExp(name) })).toBeNull();
      expect(screen.getByText(name).closest("[aria-disabled='true']")).not.toBeNull();
    }
    const planned = screen.getByText("Planned").closest("details");
    expect(planned).not.toBeNull();
    expect(planned).not.toHaveAttribute("open");
    expect(planned?.querySelectorAll("[aria-disabled='true']")).toHaveLength(6);
    expect(screen.queryByText("Deferred")).toBeNull();
  });

  it("keeps labels available to screen readers when collapsed", () => {
    render(
      <MemoryRouter>
        <Sidebar collapsed />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Skills" })).toBeInTheDocument();
  });
});

describe("activity items", () => {
  it("keeps model commentary apart from recorded system facts and joins its chunks", () => {
    const items = toItems([
      event(1, "status", { status: "running" }),
      event(2, "commentary", { text: "All " }, "model"),
      event(3, "commentary", { text: "good." }, "model"),
      event(4, "error", { reason: "path_denied" }),
      event(5, "artifact", { relpath: "abc/report.md", sha256: "0123456789abcdef" }),
    ]);
    expect(items.map((i) => i.type)).toEqual(["system", "model", "system", "system"]);
    const model = items[1];
    expect(model?.type === "model" && model.text).toBe("All good.");
    expect(items[2]?.type === "system" && items[2].text).toMatch(/approved root/);
    expect(items[3]?.type === "system" && items[3].text).toBe("Saved report.md (sha256 0123456789…)");
  });

  it("does not let model text pose as a status line", () => {
    const [item] = toItems([event(1, "commentary", { text: "Status: succeeded" }, "model")]);
    expect(item?.type).toBe("model");
  });
});

const run = (over: Partial<Run>): Run => ({
  id: "r",
  skill_id: "s",
  skill_version: "1.0.0",
  manifest_hash: "h",
  input: {},
  requested_by: "owner",
  status: "succeeded",
  provider: null,
  model: null,
  routing_reason: null,
  usage: null,
  error_type: null,
  cancel_requested: false,
  created_at: "2026-01-01T00:00:00Z",
  started_at: null,
  finished_at: null,
  ...over,
});

describe("summariseUsage", () => {
  it("never turns a missing measurement into zero", () => {
    const summary = summariseUsage([
      run({ usage: { measured: false, note: "no model used" } }),
      run({ usage: null, status: "failed" }),
      run({ usage: null, status: "running" }),
    ]);
    expect(summary).toEqual({ tokens: 0, measuredRuns: 0, unmeasuredRuns: 2, billed: 0 });
  });

  it("adds up only measured runs", () => {
    const summary = summariseUsage([
      run({ usage: { measured: true, input_tokens: 10, output_tokens: 5, billed_usd: 0 } }),
      run({ usage: { measured: true, input_tokens: 1, output_tokens: 1, billed_usd: 0.5 } }),
    ]);
    expect(summary).toEqual({ tokens: 17, measuredRuns: 2, unmeasuredRuns: 0, billed: 0.5 });
  });
});

describe("loginMessage", () => {
  it("explains each failure without echoing server text", () => {
    expect(loginMessage(new ApiError(401, "invalid"))).toBe("That token was not accepted.");
    expect(loginMessage(new ApiError(429, "rate"))).toMatch(/Too many attempts/);
    expect(loginMessage(new ApiError(503, "x"))).toMatch(/OWNER_API_TOKEN/);
    expect(loginMessage(new ApiError(0, "unreachable"))).toMatch(/not reachable/);
    expect(loginMessage(new Error("boom"))).toBe("Sign-in failed.");
  });
});

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>;
}

describe("SkipLink", () => {
  it("moves focus to the main area and keeps the current route", () => {
    render(
      <MemoryRouter initialEntries={["/runs"]}>
        <SkipLink />
        <main id="main" tabIndex={-1} />
        <Where />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("link", { name: "Skip to content" }));
    expect(screen.getByRole("main")).toHaveFocus();
    expect(screen.getByTestId("where")).toHaveTextContent("/runs");
  });
});

describe("Skills page", () => {
  afterEach(() => vi.restoreAllMocks());

  it("keeps the skill form when a later refresh fails", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const skill: Skill = {
        id: "project-status",
        version: "1",
        description: "Report on a repo",
        risk_tier: "read",
        approval_required: false,
        timeout_seconds: 30,
        schedulable: false,
        manifest_hash: "h",
        input_schema: {},
      };
      const load = vi.spyOn(api, "skills").mockResolvedValueOnce([skill]).mockRejectedValue(new ApiError(0, "unreachable"));
      render(
        <MemoryRouter>
          <FocusProvider>
            <Skills />
          </FocusProvider>
        </MemoryRouter>,
      );
      expect(await screen.findByRole("list", { name: "Registered skills" })).toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(61_000); // the next poll fails
      });
      expect(load).toHaveBeenCalledTimes(2);
      expect(screen.getByRole("list", { name: "Registered skills" })).toBeInTheDocument();
      expect(screen.queryByText(/not reachable/i)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
