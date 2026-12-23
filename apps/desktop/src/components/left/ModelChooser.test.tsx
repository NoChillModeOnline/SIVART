import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ipc } from "../../lib/ipc";
import type { LocalModels } from "../../lib/types";
import { useConnectionStore } from "../../store/useConnectionStore";
import { ModelChooser } from "./ModelChooser";

const base: LocalModels = {
  detected: [
    { runtime: "ollama", model: "qwen3.6:35b-a3b" },
    { runtime: "lmstudio", model: "l1" },
  ],
  selected: null,
  pinned: false,
};

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  useConnectionStore.setState({ status: "disconnected", error: null });
});

const setStatus = (status: "connected" | "reconnecting") => act(() => useConnectionStore.getState().setStatus(status));
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("ModelChooser", () => {
  it("lists what was found and sends the pick", async () => {
    vi.spyOn(ipc, "localModels").mockResolvedValue(base);
    const choose = vi
      .spyOn(ipc, "chooseLocalModel")
      .mockResolvedValue({ ...base, selected: base.detected[1] ?? null });
    render(<ModelChooser />);
    fireEvent.click(await screen.findByRole("radio", { name: /l1/ }));
    await waitFor(() => expect(choose).toHaveBeenCalledWith({ runtime: "lmstudio", model: "l1" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /l1/ })).toBeChecked());
  });

  it("goes back to automatic", async () => {
    vi.spyOn(ipc, "localModels").mockResolvedValue({ ...base, selected: base.detected[1] ?? null });
    const clear = vi.spyOn(ipc, "clearLocalModel").mockResolvedValue(base);
    render(<ModelChooser />);
    fireEvent.click(await screen.findByRole("radio", { name: /Automatic/ }));
    await waitFor(() => expect(clear).toHaveBeenCalled());
  });

  it("stays switchable and says Automatic uses OLLAMA_MODEL", async () => {
    vi.spyOn(ipc, "localModels").mockResolvedValue({ ...base, pinned: true });
    render(<ModelChooser />);
    expect(await screen.findByText(/OLLAMA_MODEL/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /l1/ })).toBeEnabled();
  });

  it("says so when nothing is installed, and shows a failure as its code", async () => {
    vi.spyOn(ipc, "localModels").mockResolvedValueOnce({ ...base, detected: [] });
    const { unmount } = render(<ModelChooser />);
    expect(await screen.findByText("No local model found.")).toBeInTheDocument();
    unmount();
    vi.spyOn(ipc, "localModels").mockRejectedValueOnce("unreachable");
    render(<ModelChooser />);
    expect(await screen.findByRole("alert")).toHaveTextContent("unreachable");
  });

  it("gives each stage its own model and can put it back", async () => {
    const stages = { SCANNER: null, PLANNER: base.detected[1] ?? null, WORKER: null, AUDITOR: null };
    vi.spyOn(ipc, "localModels").mockResolvedValue({ ...base, stages });
    const choose = vi.spyOn(ipc, "chooseLocalModel").mockResolvedValue({ ...base, stages });
    const clear = vi.spyOn(ipc, "clearLocalModel").mockResolvedValue({ ...base, stages });
    render(<ModelChooser />);
    expect(await screen.findByRole("combobox", { name: "Planner" })).toHaveValue("lmstudio/l1");
    fireEvent.change(screen.getByRole("combobox", { name: "Worker" }), {
      target: { value: "ollama/qwen3.6:35b-a3b" },
    });
    await waitFor(() => expect(choose).toHaveBeenCalledWith(base.detected[0], "WORKER"));
    fireEvent.change(screen.getByRole("combobox", { name: "Planner" }), { target: { value: "" } });
    await waitFor(() => expect(clear).toHaveBeenCalledWith("PLANNER"));
  });

  it("loads the list after sign-in, when the first try was too early", async () => {
    const load = vi.spyOn(ipc, "localModels").mockRejectedValueOnce("not_connected").mockResolvedValue(base);
    render(<ModelChooser />);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    setStatus("connected");
    expect(await screen.findByRole("radio", { name: /l1/ })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("retries while connected with no model, and stops once one is found", async () => {
    vi.useFakeTimers();
    useConnectionStore.setState({ status: "connected" });
    const load = vi
      .spyOn(ipc, "localModels")
      .mockResolvedValueOnce({ ...base, detected: [] })
      .mockRejectedValueOnce("unreachable")
      .mockResolvedValue(base);
    render(<ModelChooser />);
    await advance(0);
    expect(screen.getByText("No local model found.")).toBeInTheDocument();
    await advance(5_000);
    await advance(5_000);
    expect(screen.getByRole("radio", { name: /l1/ })).toBeInTheDocument();
    await advance(30_000);
    expect(load).toHaveBeenCalledTimes(3);
  });

  it("ignores a late failure from before sign-in", async () => {
    let fail: (reason: string) => void = () => undefined;
    vi.spyOn(ipc, "localModels")
      .mockReturnValueOnce(new Promise((_, reject) => (fail = reject)))
      .mockResolvedValue(base);
    render(<ModelChooser />);
    setStatus("connected");
    expect(await screen.findByRole("radio", { name: /l1/ })).toBeInTheDocument();
    await act(async () => fail("not_connected"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("stops retrying when it goes away", async () => {
    vi.useFakeTimers();
    useConnectionStore.setState({ status: "connected" });
    const load = vi.spyOn(ipc, "localModels").mockResolvedValue({ ...base, detected: [] });
    const { unmount } = render(<ModelChooser />);
    await advance(0);
    unmount();
    await advance(30_000);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("does not let an older load undo the owner's pick", async () => {
    let finish: (m: LocalModels) => void = () => undefined;
    vi.spyOn(ipc, "localModels")
      .mockResolvedValueOnce(base)
      .mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    vi.spyOn(ipc, "chooseLocalModel").mockResolvedValue({ ...base, selected: base.detected[1] ?? null });
    render(<ModelChooser />);
    const pick = await screen.findByRole("radio", { name: /l1/ });
    setStatus("connected");
    fireEvent.click(pick);
    await waitFor(() => expect(pick).toBeChecked());
    await act(async () => finish(base));
    expect(pick).toBeChecked();
  });
});
