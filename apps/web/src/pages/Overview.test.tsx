import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import type { ApprovalRequest } from "../lib/types";
import { Overview } from "./Overview";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

const pending = (id: string, tool: string): ApprovalRequest => ({
  id,
  tool,
  fingerprint: "abcdef0123456789abcdef",
  idempotency_key: "k",
  arguments_redacted: { text: "hello" },
  requested_by: "owner",
  status: "pending",
  created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 600_000).toISOString(),
  decided_at: null,
  decided_by: null,
  hidden_fields: [],
});

function setup(approvals: ApprovalRequest[]) {
  vi.spyOn(api, "runs").mockResolvedValue([]);
  vi.spyOn(api, "health").mockResolvedValue({ status: "ok", checks: {} } as never);
  vi.spyOn(api, "approvals").mockResolvedValue(approvals);
  return render(
    <MemoryRouter>
      <Overview />
    </MemoryRouter>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe("Overview briefing", () => {
  it("puts pending approvals first, with the same two-step Approve control", async () => {
    setup([pending("a", "notes.append"), pending("b", "notes.create")]);
    expect(await screen.findByText("2 waiting on you")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(screen.getByLabelText("Approval for notes.append")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Approve" })).toHaveLength(2);
    expect(api.approvals).toHaveBeenCalledWith("pending");
  });

  it("says plainly when nothing needs a decision", async () => {
    setup([]);
    expect(await screen.findByText("Nothing is waiting on you")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("no longer advertises unbuilt features as a card", async () => {
    setup([]);
    await waitFor(() => expect(screen.queryByText("Loading…")).toBeNull());
    expect(screen.queryByText("Coming next")).toBeNull();
  });
});
