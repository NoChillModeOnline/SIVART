import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectDialog } from "../components/ConnectDialog";
import { useConnectionStore } from "../store/useConnectionStore";
import { useToastStore } from "../store/useToastStore";
import { onApiHealth } from "./events";
import { ipc } from "./ipc";
import { autoConnect, signInFromEnv } from "./session";

beforeEach(() => {
  Object.defineProperty(window, "__TAURI_INTERNALS__", { value: {}, configurable: true });
  useConnectionStore.setState({
    status: "disconnected", error: null, dialogOpen: false, envHasToken: false, envPath: null,
  });
  useToastStore.setState({ toasts: [] });
  vi.spyOn(ipc, "apiRoots").mockResolvedValue([]);
});
afterEach(() => {
  Reflect.deleteProperty(window, "__TAURI_INTERNALS__");
  vi.restoreAllMocks();
});

describe("sign in from .env", () => {
  it("connects without ever handling a token, and closes the dialog", async () => {
    const connect = vi.spyOn(ipc, "connectFromEnv").mockResolvedValueOnce();
    useConnectionStore.setState({ dialogOpen: true });
    expect(await signInFromEnv()).toBeNull();
    expect(connect).toHaveBeenCalledWith(); // no argument: the page never sees a token
    expect(useConnectionStore.getState()).toMatchObject({ status: "connected", dialogOpen: false });
  });

  it("reports a reason code and stays disconnected on failure", async () => {
    vi.spyOn(ipc, "connectFromEnv").mockRejectedValueOnce("token_missing");
    expect(await signInFromEnv()).toBe("token_missing");
    expect(useConnectionStore.getState()).toMatchObject({ status: "disconnected", error: "token_missing" });
  });
});

describe("autoConnect at launch", () => {
  it("signs in silently when .env has a token", async () => {
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({ found: true, has_token: true, path: "F:/r/.env" });
    vi.spyOn(ipc, "connectFromEnv").mockResolvedValueOnce();
    await autoConnect();
    expect(useConnectionStore.getState()).toMatchObject({
      status: "connected", dialogOpen: false, envHasToken: true, envPath: "F:/r/.env",
    });
  });

  it("asks for a token when .env has none", async () => {
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({ found: true, has_token: false, path: "F:/r/.env" });
    const connect = vi.spyOn(ipc, "connectFromEnv");
    await autoConnect();
    expect(connect).not.toHaveBeenCalled();
    expect(useConnectionStore.getState()).toMatchObject({ status: "disconnected", dialogOpen: true });
  });

  it("falls back to the dialog, with the reason, when the .env token is rejected", async () => {
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({ found: true, has_token: true, path: "F:/r/.env" });
    vi.spyOn(ipc, "connectFromEnv").mockRejectedValueOnce("unauthorized");
    await autoConnect();
    expect(useConnectionStore.getState()).toMatchObject({ status: "disconnected", dialogOpen: true, error: "unauthorized" });
  });

  it("does nothing in a plain browser", async () => {
    Reflect.deleteProperty(window, "__TAURI_INTERNALS__");
    const status = vi.spyOn(ipc, "envStatus");
    await autoConnect();
    expect(status).not.toHaveBeenCalled();
  });
});

describe("an ended session with a token in .env", () => {
  beforeEach(() => {
    vi.spyOn(ipc, "disconnect").mockResolvedValue();
    useConnectionStore.setState({ status: "connected", envHasToken: true, envPath: "F:/r/.env" });
  });

  it("is renewed quietly: no dialog, a toast says so", async () => {
    vi.spyOn(ipc, "connectFromEnv").mockResolvedValueOnce();
    onApiHealth("unauthorized");
    await waitFor(() => expect(useToastStore.getState().toasts.at(-1)?.text).toContain("renewed from .env"));
    expect(useConnectionStore.getState()).toMatchObject({ status: "connected", dialogOpen: false });
  });

  it("asks the owner only if renewing fails", async () => {
    vi.spyOn(ipc, "connectFromEnv").mockRejectedValueOnce("unauthorized");
    onApiHealth("unauthorized");
    await waitFor(() => expect(useConnectionStore.getState().dialogOpen).toBe(true));
    expect(useConnectionStore.getState().error).toBe("session_expired");
  });
});

describe("connect dialog", () => {
  it("offers the .env token, naming the file, and signs in with it", async () => {
    useConnectionStore.setState({ envHasToken: true, envPath: "F:/r/.env", dialogOpen: true });
    const connect = vi.spyOn(ipc, "connectFromEnv").mockResolvedValueOnce();
    const onOpenChange = vi.fn();
    render(<ConnectDialog open onOpenChange={onOpenChange} />);
    expect(screen.getByText("F:/r/.env")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use token from .env" }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(connect).toHaveBeenCalled();
  });

  it("hides the button when .env has no token", () => {
    useConnectionStore.setState({ envHasToken: false, envPath: null });
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Use token from .env" })).toBeNull();
  });
});
