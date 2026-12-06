import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { DECIDED_LIMIT, argLines, countdownText, mergeRows, secondsLeft, soonestFirst } from "../lib/approvals";
import { reasonText } from "../lib/reasons";
import type { ApprovalRequest } from "../lib/types";
import { Approvals } from "./Approvals";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

const FUTURE = new Date(Date.now() + 3_600_000).toISOString();

const req = (over: Partial<ApprovalRequest> = {}): ApprovalRequest => ({
  id: "11111111-1111-1111-1111-111111111111",
  tool: "notes.append",
  fingerprint: "abcdef0123456789abcdef",
  idempotency_key: "k",
  arguments_redacted: { text: "hello", token: "[redacted]" },
  requested_by: "owner",
  status: "pending",
  created_at: new Date().toISOString(),
  expires_at: FUTURE,
  decided_at: null,
  decided_by: null,
  hidden_fields: ["token"],
  ...over,
});

afterEach(() => vi.restoreAllMocks());

describe("approval helpers", () => {
  it("counts down in whole seconds and never goes negative", () => {
    const now = Date.parse("2026-01-01T00:00:00Z");
    expect(secondsLeft("2026-01-01T00:01:05Z", now)).toBe(65);
    expect(secondsLeft("2026-01-01T00:01:05Z", now + 70_000)).toBe(0);
    expect(secondsLeft("garbage", now)).toBe(0);
    expect(countdownText(65)).toBe("1m 5s left");
    expect(countdownText(7300)).toBe("2h 1m left");
    expect(countdownText(9)).toBe("9s left");
    expect(countdownText(0)).toBe("expired");
  });

  it("maps decision errors to reason text", () => {
    for (const code of ["not_pending", "expired", "not_owner", "unknown_request"]) {
      expect(reasonText(code)).not.toBe(code);
    }
  });

  it("marks hidden fields even when no value is present", () => {
    const lines = argLines({ arguments_redacted: { a: 1 }, hidden_fields: ["secret"] });
    expect(lines).toEqual([
      { key: "a", hidden: false, text: "1" },
      { key: "secret", hidden: true, text: "" },
    ]);
  });

  it("keeps a just-decided request visible on the pending tab with the returned status", () => {
    const decided = req({ status: "approved" });
    expect(mergeRows([], { [decided.id]: decided }, "pending")).toEqual([decided]);
    expect(mergeRows([], { [decided.id]: decided }, "decided")).toEqual([]);
  });

  it("sorts by soonest expiry and puts unparsable dates last", () => {
    const a = req({ id: "a", expires_at: "2099-01-02T00:00:00Z" });
    const b = req({ id: "b", expires_at: "2099-01-01T00:00:00Z" });
    const bad = req({ id: "bad", expires_at: "not a date" });
    expect(soonestFirst([bad, a, b]).map((r) => r.id)).toEqual(["b", "a", "bad"]);
  });

  it("drops non-pending server rows from the pending tab", () => {
    const stale = req({ status: "approved" });
    expect(mergeRows([stale], {}, "pending")).toEqual([]);
    expect(mergeRows([req()], {}, "pending")).toHaveLength(1);
  });

  it("says nothing has run on an approved row", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req({ status: "approved", decided_at: FUTURE })]);
    render(<Approvals />);
    fireEvent.click(screen.getByRole("tab", { name: "Decided" }));
    expect(await screen.findByText(/Approved\. Nothing has run yet/)).toBeTruthy();
  });
});

describe("Approvals page", () => {
  it("renders arguments as text, never as HTML", async () => {
    const evil = '<img src=x onerror="alert(1)">';
    vi.spyOn(api, "approvals").mockResolvedValue([req({ arguments_redacted: { text: evil } })]);
    const { container } = render(<Approvals />);
    expect(await screen.findByText(new RegExp("onerror"))).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("hidden")).toBeInTheDocument();
    expect(screen.getByText("abcdef012345")).toBeInTheDocument();
    expect(screen.getByText(/\d+[hms] left/)).toBeInTheDocument();
    // The window drains from full: this request has an hour and was made just now.
    const drain = document.querySelector<HTMLElement>("[data-drain]");
    expect(drain).not.toBeNull();
    expect(Number(drain?.dataset["drain"])).toBeGreaterThan(95);
    expect(drain).toHaveAttribute("aria-hidden", "true");
  });

  it("needs a second click that previews the exact tool and arguments before approving", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req()]);
    const approve = vi.spyOn(api, "approve").mockResolvedValue(req({ status: "approved" }));
    render(<Approvals />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(approve).not.toHaveBeenCalled();
    const group = screen.getByRole("group", { name: "Confirm approval" });
    expect(group).toHaveTextContent("notes.append");
    expect(group).toHaveTextContent("hello");
    fireEvent.click(screen.getByRole("button", { name: /Confirm approve notes\.append/ }));
    await waitFor(() => expect(approve).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("approved")).toBeInTheDocument();
  });

  it("shows the reason for a 409 and does not claim a decision", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req()]);
    vi.spyOn(api, "deny").mockRejectedValue(new ApiError(409, "expired"));
    render(<Approvals />);
    fireEvent.click(await screen.findByRole("button", { name: "Deny" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(reasonText("expired"));
    expect(screen.queryByText("denied")).toBeNull();
  });

  it("shows 403 not_owner", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req()]);
    vi.spyOn(api, "deny").mockRejectedValue(new ApiError(403, "not_owner"));
    render(<Approvals />);
    fireEvent.click(await screen.findByRole("button", { name: "Deny" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(reasonText("not_owner"));
  });

  it("moves between filter tabs with the arrow keys and keeps one tab stop", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([]);
    render(<Approvals />);
    const pending = screen.getByRole("tab", { name: /^Pending/ });
    const decided = screen.getByRole("tab", { name: "Decided" });
    expect(pending).toHaveAttribute("tabindex", "0");
    expect(decided).toHaveAttribute("tabindex", "-1");
    pending.focus();
    fireEvent.keyDown(pending, { key: "ArrowRight" });
    expect(decided).toHaveAttribute("aria-selected", "true");
    expect(decided).toHaveFocus();
    fireEvent.keyDown(decided, { key: "ArrowLeft" });
    expect(pending).toHaveAttribute("aria-selected", "true");
    expect(pending).toHaveFocus();
  });

  it("shows the pending count and links the tab to its panel", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req(), req({ id: "b" })]);
    render(<Approvals />);
    expect(await screen.findByRole("tab", { name: "Pending (2)" })).toHaveAttribute("aria-controls", "approvals-panel");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "approvals-tab-pending");
  });

  it("lists the request that expires first at the top", async () => {
    const later = req({ id: "later", tool: "tool.later", expires_at: new Date(Date.now() + 7200_000).toISOString() });
    const sooner = req({ id: "sooner", tool: "tool.sooner", expires_at: new Date(Date.now() + 600_000).toISOString() });
    vi.spyOn(api, "approvals").mockResolvedValue([later, sooner]);
    render(<Approvals />);
    const cards = await screen.findAllByRole("region");
    expect(cards[0]).toHaveAccessibleName("Approval for tool.sooner");
  });

  it("shows the arguments once and highlights them when approval is armed, without taking focus to Confirm", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req()]);
    render(<Approvals />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(screen.getAllByText("hello")).toHaveLength(1);
    expect(screen.getByRole("group", { name: "Confirm approval" })).toHaveFocus();
    expect(screen.getByRole("button", { name: /Confirm approve/ })).not.toHaveFocus();
  });

  it("arms on A and denies on D from a focused card, but never approves without the confirm click", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req()]);
    const approve = vi.spyOn(api, "approve");
    const deny = vi.spyOn(api, "deny").mockResolvedValue(req({ status: "denied" }));
    render(<Approvals />);
    const card = await screen.findByRole("region", { name: /Approval for/ });
    fireEvent.keyDown(card, { key: "a" });
    expect(screen.getByRole("group", { name: "Confirm approval" })).toBeInTheDocument();
    expect(approve).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.keyDown(card, { key: "d" });
    await waitFor(() => expect(deny).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Denied. Nothing will run.")).toBeInTheDocument();
  });

  it("ignores A and D typed inside a control and on a lapsed request", async () => {
    const old = req({ id: "old", tool: "tool.lapsed", expires_at: new Date(Date.now() - 1000).toISOString() });
    vi.spyOn(api, "approvals").mockResolvedValue([req(), old]);
    const deny = vi.spyOn(api, "deny");
    render(<Approvals />);
    const buttons = await screen.findAllByRole("button", { name: "Deny" });
    expect(buttons).toHaveLength(1);
    fireEvent.keyDown(buttons[0]!, { key: "d" });
    const lapsed = screen.getByRole("region", { name: "Approval for tool.lapsed" });
    expect(lapsed).not.toHaveAttribute("tabindex");
    fireEvent.keyDown(lapsed, { key: "d" });
    expect(deny).not.toHaveBeenCalled();
  });

  it("points an approved request to Workflows instead of a button that is not on this page", async () => {
    vi.spyOn(api, "approvals").mockResolvedValue([req({ status: "approved", decided_at: FUTURE })]);
    render(<Approvals />);
    fireEvent.click(screen.getByRole("tab", { name: "Decided" }));
    expect(await screen.findByRole("link", { name: "Workflows" })).toHaveAttribute("href", "#/workflows");
  });

  it("caps the decided list and reveals the rest on request", async () => {
    const many = Array.from({ length: DECIDED_LIMIT + 3 }, (_, i) => req({ id: `d${i}`, status: "denied", decided_at: FUTURE }));
    vi.spyOn(api, "approvals").mockResolvedValue(many);
    render(<Approvals />);
    fireEvent.click(screen.getByRole("tab", { name: "Decided" }));
    await screen.findByRole("button", { name: `Show all ${many.length}` });
    expect(screen.getAllByRole("region")).toHaveLength(DECIDED_LIMIT);
    fireEvent.click(screen.getByRole("button", { name: `Show all ${many.length}` }));
    expect(screen.getAllByRole("region")).toHaveLength(many.length);
  });

  it("shows empty and error states", async () => {
    const spy = vi.spyOn(api, "approvals").mockResolvedValue([]);
    const view = render(<Approvals />);
    expect(await screen.findByText(/^Nothing is waiting for approval\./)).toBeInTheDocument();
    view.unmount();
    spy.mockRejectedValue(new ApiError(0, "unreachable"));
    render(<Approvals />);
    expect(await screen.findByText(reasonText("unreachable"))).toBeInTheDocument();
  });
});
