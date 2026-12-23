import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConnectDialog } from "../components/ConnectDialog";
import { useConnectionStore } from "../store/useConnectionStore";
import { useToastStore } from "../store/useToastStore";
import { onApiHealth } from "./events";
import { emergencyHalt } from "./halt";
import { ipc } from "./ipc";
import { autoConnect, connectByHand, signInFromEnv } from "./session";

const DEFAULT_TARGET = { api_base: "http://127.0.0.1:8000", api_source: "default" };

beforeEach(() => {
  Object.defineProperty(window, "__TAURI_INTERNALS__", { value: {}, configurable: true });
  useConnectionStore.setState({
    status: "disconnected", error: null, dialogOpen: false, envHasToken: false, envPath: null,
    apiBase: null, apiSource: "default",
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
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({ found: true, has_token: true, path: "F:/r/.env", ...DEFAULT_TARGET });
    vi.spyOn(ipc, "connectFromEnv").mockResolvedValueOnce();
    await autoConnect();
    expect(useConnectionStore.getState()).toMatchObject({
      status: "connected", dialogOpen: false, envHasToken: true, envPath: "F:/r/.env",
    });
  });

  it("asks for a token when .env has none", async () => {
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({ found: true, has_token: false, path: "F:/r/.env", ...DEFAULT_TARGET });
    const connect = vi.spyOn(ipc, "connectFromEnv");
    await autoConnect();
    expect(connect).not.toHaveBeenCalled();
    expect(useConnectionStore.getState()).toMatchObject({ status: "disconnected", dialogOpen: true });
  });

  it("falls back to the dialog, with the reason, when the .env token is rejected", async () => {
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({ found: true, has_token: true, path: "F:/r/.env", ...DEFAULT_TARGET });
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

describe("an API that is not answering yet", () => {
  const env = { found: true, has_token: true, path: "F:/r/.env", ...DEFAULT_TARGET };
  const state = () => useConnectionStore.getState();
  const wait = (times = 1) => vi.advanceTimersByTimeAsync(5000 * times);

  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(ipc, "envStatus").mockResolvedValue(env);
    vi.spyOn(ipc, "disconnect").mockResolvedValue();
    vi.spyOn(ipc, "emergencyHalt").mockResolvedValue();
    useConnectionStore.setState({ dialogOpen: true });
  });
  afterEach(async () => {
    state().setStatus("disconnected"); // ends any loop still waiting
    await wait();
    vi.useRealTimers();
  });

  it("is retried at launch until it answers, without a dialog", async () => {
    const connect = vi.spyOn(ipc, "connectFromEnv")
      .mockRejectedValueOnce("unreachable")
      .mockRejectedValueOnce("unreachable")
      .mockResolvedValue();
    void autoConnect();
    await vi.advanceTimersByTimeAsync(0);
    expect(state()).toMatchObject({ status: "reconnecting", error: "unreachable", dialogOpen: false });
    await wait(2);
    expect(state()).toMatchObject({ status: "connected", dialogOpen: false });
    await wait(3);
    expect(connect).toHaveBeenCalledTimes(3);
  });

  it("runs one loop when launch sign-in is asked for twice", async () => {
    const connect = vi.spyOn(ipc, "connectFromEnv").mockRejectedValueOnce("unreachable").mockResolvedValue();
    void autoConnect();
    void autoConnect();
    await wait();
    expect(state().status).toBe("connected");
    expect(connect).toHaveBeenCalledTimes(2);
  });

  it("is retried when renewing an ended session", async () => {
    useConnectionStore.setState({ status: "connected", envHasToken: true, dialogOpen: false });
    vi.spyOn(ipc, "connectFromEnv").mockRejectedValueOnce("unreachable").mockResolvedValue();
    onApiHealth("unauthorized");
    await wait();
    expect(state()).toMatchObject({ status: "connected", dialogOpen: false });
    expect(useToastStore.getState().toasts.at(-1)?.text).toContain("renewed from .env");
  });

  it.each(["unauthorized", "rate_limited"])("stops retrying and asks the owner on %s", async (code) => {
    const connect = vi.spyOn(ipc, "connectFromEnv").mockRejectedValueOnce("unreachable").mockRejectedValue(code);
    void autoConnect();
    await wait(4);
    expect(state()).toMatchObject({ status: "disconnected", error: code, dialogOpen: true });
    expect(connect).toHaveBeenCalledTimes(2);
  });

  it("stops retrying after an emergency halt", async () => {
    const connect = vi.spyOn(ipc, "connectFromEnv").mockRejectedValue("unreachable");
    void autoConnect();
    await vi.advanceTimersByTimeAsync(0);
    await emergencyHalt();
    await wait(3);
    expect(state().status).toBe("disconnected");
    expect(connect).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["the first attempt", 0],
    ["a retry", 1],
  ])("drops a sign-in that lands after a halt during %s", async (_name, earlierFailures) => {
    let land: () => void = () => undefined;
    const connect = vi.spyOn(ipc, "connectFromEnv");
    if (earlierFailures === 1) connect.mockRejectedValueOnce("unreachable");
    connect.mockImplementationOnce(() => new Promise<void>((resolve) => (land = resolve)));
    void autoConnect();
    await wait(earlierFailures);
    await emergencyHalt();
    land();
    await wait();
    expect(state().status).toBe("disconnected");
    expect(ipc.emergencyHalt).toHaveBeenCalledTimes(2); // the owner's, then on the late session
  });

  it("stops retrying once the owner connects by hand", async () => {
    const connect = vi.spyOn(ipc, "connectFromEnv").mockRejectedValue("unreachable");
    void autoConnect();
    await vi.advanceTimersByTimeAsync(0);
    state().setStatus("connected");
    await wait(3);
    expect(state().status).toBe("connected");
    expect(connect).toHaveBeenCalledTimes(1);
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

describe("which API address the app is using", () => {
  it("remembers the address and where it came from at launch", async () => {
    vi.spyOn(ipc, "envStatus").mockResolvedValueOnce({
      found: true, has_token: false, path: "F:/r/.env", api_base: "http://127.0.0.1:9000", api_source: "environment",
    });
    await autoConnect();
    expect(useConnectionStore.getState()).toMatchObject({ apiBase: "http://127.0.0.1:9000", apiSource: "environment" });
  });

  it("shows the address and its source in the dialog, so a wrong port is visible", () => {
    useConnectionStore.setState({ apiBase: "http://127.0.0.1:9000", apiSource: "environment" });
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    expect(screen.getByText("http://127.0.0.1:9000")).toBeInTheDocument();
    expect(screen.getByText(/SIVART_API_URL in the environment/)).toBeInTheDocument();
  });

  it("says the default address is the default", () => {
    useConnectionStore.setState({ apiBase: "http://127.0.0.1:8000", apiSource: "default" });
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    expect(screen.getByText(/default address/)).toBeInTheDocument();
  });

  it("names the address it could not reach instead of assuming port 8000", () => {
    useConnectionStore.setState({ apiBase: "http://127.0.0.1:9000", apiSource: ".env", error: "unreachable" });
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("http://127.0.0.1:9000");
    expect(alert).toHaveTextContent("SIVART_API_URL in .env");
    expect(alert).not.toHaveTextContent("8000");
  });

  it("explains a refused address without echoing it", () => {
    useConnectionStore.setState({ apiBase: null, apiSource: "environment" });
    render(<ConnectDialog open onOpenChange={vi.fn()} />);
    expect(screen.getByText(/not a plain http address on this machine/)).toBeInTheDocument();
  });
});

describe("sign-ins that overlap", () => {
  const later = () => {
    let done: () => void = () => undefined;
    return { promise: new Promise<void>((resolve) => (done = resolve)), done: () => done() };
  };

  it("sends the halt again when it lands during a sign-in", async () => {
    const login = later();
    const connect = vi.spyOn(ipc, "connectFromEnv").mockReturnValueOnce(login.promise);
    const halt = vi.spyOn(ipc, "emergencyHalt").mockResolvedValue();
    const drop = vi.spyOn(ipc, "disconnect").mockResolvedValue();
    const signIn = signInFromEnv();
    await vi.waitFor(() => expect(connect).toHaveBeenCalled());
    await emergencyHalt(); // reaches no session: there is none yet
    login.done();
    await signIn;
    expect(halt).toHaveBeenCalledTimes(2);
    expect(drop).not.toHaveBeenCalled();
    expect(useConnectionStore.getState().status).toBe("disconnected");
  });

  it("runs a sign-in by hand after the background one, and drops the background session", async () => {
    const calls: string[] = [];
    const login = later();
    vi.spyOn(ipc, "connectFromEnv").mockImplementation(() => (calls.push("env"), login.promise));
    vi.spyOn(ipc, "disconnect").mockImplementation(async () => void calls.push("drop"));
    vi.spyOn(ipc, "connect").mockImplementation(async () => void calls.push("hand"));
    const background = signInFromEnv();
    await vi.waitFor(() => expect(calls).toEqual(["env"]));
    const byHand = connectByHand("t");
    login.done();
    await background;
    expect(await byHand).toBeNull();
    expect(calls).toEqual(["env", "drop", "hand"]);
  });
});
