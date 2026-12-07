import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./api";
import { reasonText, routingText } from "./reasons";
import type { RunEventView } from "./types";
import { usePoll } from "./usePoll";
import { mergeEvent, useRunEvents } from "./useRunEvents";

vi.mock("../state/auth", () => {
  const auth = { state: "in", signIn: vi.fn(), signOut: vi.fn(), expire: vi.fn() };
  return { useAuth: () => auth };
});

describe("usePoll", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("does not refresh while the document is hidden", async () => {
    vi.useFakeTimers();
    const load = vi.fn().mockResolvedValue(1);
    renderHook(() => usePoll(load, 1000));
    await act(async () => {});
    expect(load).toHaveBeenCalledTimes(1);
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    await act(async () => {
      vi.advanceTimersByTime(3000);
    });
    expect(load).toHaveBeenCalledTimes(1);
    hidden.mockReturnValue(false);
    await act(async () => {
      vi.advanceTimersByTime(1000);
    });
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("explains a 429 in plain words", () => {
    expect(reasonText("rate limit exceeded")).not.toBe("rate limit exceeded");
  });
});

function respond(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status });
}

describe("api client", () => {
  const fetchMock = vi.fn();
  beforeEach(() => vi.stubGlobal("fetch", fetchMock));
  afterEach(() => {
    fetchMock.mockReset();
    vi.unstubAllGlobals();
  });

  it("sends the CSRF header on writes but not on reads", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(respond(200, [])));
    await api.runs();
    await api.stopAll();
    const read = new Headers(fetchMock.mock.calls[0]?.[1]?.headers);
    const write = new Headers(fetchMock.mock.calls[1]?.[1]?.headers);
    expect(read.has("x-sivart-csrf")).toBe(false);
    expect(write.get("x-sivart-csrf")).toBe("1");
    expect(fetchMock.mock.calls[1]?.[1]?.credentials).toBe("same-origin");
  });

  it("logs in with the token in a header, never in the URL or body", async () => {
    fetchMock.mockResolvedValue(respond(200, { expires_at: "x" }));
    await api.login("s3cret-token");
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("/session");
    expect(new Headers(init.headers).get("authorization")).toBe("Bearer s3cret-token");
    expect(init.body).toBeUndefined();
  });

  it("turns an error response into a status and a reason code only", async () => {
    fetchMock.mockResolvedValue(respond(404, { detail: "unknown_run", trace: "do not show" }));
    const error = await api.run("x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(404);
    expect((error as ApiError).detail).toBe("unknown_run");
    expect(String(error)).not.toContain("do not show");
  });

  it("falls back to a generic code when the error body is not usable", async () => {
    fetchMock.mockResolvedValue(new Response("<html>oops</html>", { status: 502 }));
    const error = (await api.skills().catch((e: unknown) => e)) as ApiError;
    expect(error.status).toBe(502);
    expect(error.detail).toBe("error");
  });

  it("reports an unreachable API as status 0", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const error = (await api.status().catch((e: unknown) => e)) as ApiError;
    expect(error.status).toBe(0);
    expect(error.detail).toBe("unreachable");
  });
});

describe("reason text", () => {
  it("explains known codes and passes unknown ones through", () => {
    expect(reasonText("path_denied")).toMatch(/approved root/);
    expect(reasonText("unsafe_repo_config")).toMatch(/runs? programs/);
    expect(reasonText("brand_new_code")).toBe("brand_new_code");
    expect(reasonText(null)).toBe("");
    expect(routingText("no_model_configured")).toBe("No model configured");
    expect(routingText("ollama_detected")).toBe("Local model (Ollama), found automatically");
  });
});

const event = (seq: number, kind: RunEventView["kind"] = "status"): RunEventView => ({
  seq,
  kind,
  source: "system",
  payload: {},
  at: "2026-01-01T00:00:00Z",
});

describe("mergeEvent", () => {
  it("ignores a replayed sequence number and keeps order", () => {
    let list: RunEventView[] = [];
    for (const seq of [2, 1, 2, 3, 1]) list = mergeEvent(list, event(seq));
    expect(list.map((e) => e.seq)).toEqual([1, 2, 3]);
  });
});

class FakeEventSource {
  static CLOSED = 2;
  static instances: FakeEventSource[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  private listeners = new Map<string, ((m: MessageEvent<string>) => void)[]>();

  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(name: string, handler: (m: MessageEvent<string>) => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), handler]);
  }
  close() {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }
  emit(name: string, data: string) {
    for (const handler of this.listeners.get(name) ?? [])
      handler(new MessageEvent(name, { data }));
  }
}

describe("useRunEvents", () => {
  beforeEach(() => {
    FakeEventSource.instances = [];
    vi.stubGlobal("EventSource", FakeEventSource);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("stays idle without a run", () => {
    const { result } = renderHook(() => useRunEvents(null));
    expect(result.current.connection).toBe("idle");
    expect(FakeEventSource.instances).toHaveLength(0);
  });

  it("collects events, survives a replay and a bad frame, and ends cleanly", () => {
    const { result } = renderHook(() => useRunEvents("run-1"));
    const source = FakeEventSource.instances[0]!;
    expect(source.url).toBe("/runs/run-1/events");

    act(() => {
      source.emit("status", JSON.stringify(event(1)));
      source.emit("status", JSON.stringify(event(1))); // replay after a reconnect
      source.emit("commentary", "{not json");
      source.emit("status", JSON.stringify(event(2)));
    });
    expect(result.current.events.map((e) => e.seq)).toEqual([1, 2]);
    expect(result.current.connection).toBe("live");

    act(() => source.emit("end", "{}"));
    expect(result.current.connection).toBe("ended");
    expect(source.closed).toBe(true);
  });

  it("shows reconnecting while the browser retries and lost when it gives up", () => {
    const { result } = renderHook(() => useRunEvents("run-2"));
    const source = FakeEventSource.instances[0]!;
    act(() => source.onerror?.());
    expect(result.current.connection).toBe("reconnecting");
    source.readyState = FakeEventSource.CLOSED;
    act(() => source.onerror?.());
    expect(result.current.connection).toBe("lost");
  });

  it("closes the stream when the run changes or the view unmounts", () => {
    const { rerender, unmount } = renderHook(({ id }) => useRunEvents(id), {
      initialProps: { id: "a" as string | null },
    });
    const first = FakeEventSource.instances[0]!;
    rerender({ id: "b" });
    expect(first.closed).toBe(true);
    const second = FakeEventSource.instances[1]!;
    unmount();
    expect(second.closed).toBe(true);
  });
});
