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

afterEach(() => vi.restoreAllMocks());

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

  it("loads again once signed in, so it does not keep saying not_connected", async () => {
    useConnectionStore.setState({ status: "disconnected" });
    vi.spyOn(ipc, "localModels").mockRejectedValueOnce("not_connected").mockResolvedValue(base);
    render(<ModelChooser />);
    expect(await screen.findByRole("alert")).toHaveTextContent("not_connected");
    act(() => useConnectionStore.getState().setStatus("connected"));
    expect(await screen.findByRole("radio", { name: /l1/ })).toBeEnabled();
    expect(screen.queryByRole("alert")).toBeNull();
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
});
