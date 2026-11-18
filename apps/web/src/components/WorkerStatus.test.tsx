import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import type { ProviderStatus, Run } from "../lib/types";
import { Runs } from "../pages/Runs";
import { WORKER_COMMAND, WorkerChip, WorkerNotice } from "./WorkerStatus";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

const status = (worker: ProviderStatus["worker"]): ProviderStatus => ({
  provider: "fake",
  is_model: true,
  reason: "test",
  worker,
});

const run = (id: string, state: string): Run =>
  ({
    id, skill_id: "project-status", skill_version: "1", manifest_hash: "h", input: {}, requested_by: "owner",
    status: state, created_at: "2026-01-01T00:00:00Z", started_at: null, finished_at: null, error_type: null,
    usage: null, routing: null, cancel_requested: false, parent_run_id: null,
  }) as unknown as Run;

afterEach(() => vi.restoreAllMocks());

describe("the worker chip", () => {
  it("says a worker is running", async () => {
    vi.spyOn(api, "status").mockResolvedValue(status("running"));
    render(<WorkerChip />);
    expect(await screen.findByText("Worker: running")).toBeInTheDocument();
  });

  it("says no worker is running, and what that means", async () => {
    vi.spyOn(api, "status").mockResolvedValue(status("absent"));
    render(<WorkerChip />);

    const chip = await screen.findByText("Worker: not running");
    expect(chip.getAttribute("title")).toContain("runs will wait");
  });

  it("says unknown, never 'not running', when the API could not tell", async () => {
    vi.spyOn(api, "status").mockResolvedValue(status("unknown"));
    render(<WorkerChip />);

    expect(await screen.findByText("Worker: unknown")).toBeInTheDocument();
    expect(screen.queryByText("Worker: not running")).toBeNull();
  });

  it("shows nothing until there is an answer, and says unknown if the status cannot be read", async () => {
    vi.spyOn(api, "status").mockRejectedValue(new ApiError(0, "unreachable"));
    render(<WorkerChip />);

    expect(await screen.findByText("Worker: unknown")).toBeInTheDocument();
  });
});

describe("the worker notice", () => {
  it("explains the wait and gives the command when no worker is running", async () => {
    vi.spyOn(api, "status").mockResolvedValue(status("absent"));
    render(<WorkerNotice />);

    const note = await screen.findByRole("status");
    expect(note.textContent).toContain("No worker running");
    expect(note.textContent).toContain(WORKER_COMMAND);
    expect(WORKER_COMMAND).toBe("uv run python -m apps.worker.main --serve");
  });

  it("is silent while a worker runs and when the API could not tell", async () => {
    const spy = vi.spyOn(api, "status").mockResolvedValue(status("running"));
    const { container, rerender } = render(<WorkerNotice />);
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();

    spy.mockResolvedValue(status("unknown"));
    rerender(<WorkerNotice key="again" />);
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
    expect(container).toBeEmptyDOMElement();
  });
});

describe("the Runs page", () => {
  const page = () =>
    render(
      <MemoryRouter>
        <Runs />
      </MemoryRouter>,
    );

  it("warns when a run is waiting and no worker is running", async () => {
    vi.spyOn(api, "runs").mockResolvedValue([run("a", "queued")]);
    vi.spyOn(api, "status").mockResolvedValue(status("absent"));
    page();

    expect(await screen.findByText(/No worker running/)).toBeInTheDocument();
  });

  it("does not warn when nothing is waiting, even with no worker", async () => {
    vi.spyOn(api, "runs").mockResolvedValue([run("a", "succeeded")]);
    vi.spyOn(api, "status").mockResolvedValue(status("absent"));
    page();

    await screen.findByLabelText("Recent runs");
    expect(screen.queryByText(/No worker running/)).toBeNull();
  });

  it("does not warn when a worker is running, even with a queued run", async () => {
    vi.spyOn(api, "runs").mockResolvedValue([run("a", "queued")]);
    vi.spyOn(api, "status").mockResolvedValue(status("running"));
    page();

    await screen.findByLabelText("Recent runs");
    expect(screen.queryByText(/No worker running/)).toBeNull();
  });
});
