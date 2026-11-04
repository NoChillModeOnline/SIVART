import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MicButton } from "../components/MicButton";
import { ipc } from "./ipc";
import { MAX_RECORD_MS, voiceMessage } from "./useRecorder";

class FakeRecorder {
  static last: FakeRecorder | null = null;
  static isTypeSupported = (t: string) => t === "audio/webm;codecs=opus";
  state: "inactive" | "recording" = "inactive";
  mimeType: string;
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  constructor(public stream: MediaStream, options?: { mimeType?: string }) {
    this.mimeType = options?.mimeType ?? "";
    FakeRecorder.last = this;
  }
  start() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob([new Uint8Array([1, 2, 3, 4])]) });
    this.onstop?.();
  }
}

const track = { stop: vi.fn() };
const stream = { getTracks: () => [track] } as unknown as MediaStream;

beforeEach(() => {
  track.stop.mockClear();
  FakeRecorder.last = null;
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  Object.defineProperty(navigator, "mediaDevices", {
    value: { getUserMedia: vi.fn().mockResolvedValue(stream) },
    configurable: true,
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const click = (name: RegExp) => fireEvent.click(screen.getByRole("button", { name }));

describe("push to talk", () => {
  it("records, sends the clip to the local speech engine and hands back the words", async () => {
    const send = vi.spyOn(ipc, "transcribeAudio").mockResolvedValue("  start a status run ");
    const onText = vi.fn();
    render(<MicButton label="Root" onText={onText} />);

    click(/Speak Root/);
    await screen.findByRole("button", { name: /Stop recording Root/ });
    click(/Stop recording/);

    await waitFor(() => expect(onText).toHaveBeenCalledWith("start a status run"));
    const [bytes, type] = send.mock.calls[0] ?? [];
    expect(Array.from(bytes ?? [])).toEqual([1, 2, 3, 4]);
    expect(type).toBe("audio/webm;codecs=opus");
    expect(track.stop).toHaveBeenCalled(); // the microphone is released
    await screen.findByRole("button", { name: /Speak Root/ });
  });

  it("stops by itself after the time limit", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(ipc, "transcribeAudio").mockResolvedValue("hi");
    render(<MicButton label="Root" onText={() => undefined} />);
    click(/Speak Root/);
    await vi.waitFor(() => expect(FakeRecorder.last?.state).toBe("recording"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(MAX_RECORD_MS + 10);
    });
    expect(FakeRecorder.last?.state).toBe("inactive");
  });

  it("explains a blocked microphone and never starts recording", async () => {
    vi.mocked(navigator.mediaDevices.getUserMedia).mockRejectedValue(new Error("NotAllowedError"));
    const send = vi.spyOn(ipc, "transcribeAudio");
    render(<MicButton label="Root" onText={() => undefined} />);
    click(/Speak Root/);
    expect(await screen.findByRole("alert")).toHaveTextContent("Microphone blocked");
    expect(send).not.toHaveBeenCalled();
  });

  it.each([
    ["model_missing", "fetch_stt_model"],
    ["voice_off", "VOICE_STT_MODEL"],
    ["rate_limited", "Too many requests"],
  ])("shows a plain message for the %s reason", async (code, text) => {
    vi.spyOn(ipc, "transcribeAudio").mockRejectedValue(code);
    render(<MicButton label="Root" onText={() => undefined} />);
    click(/Speak Root/);
    await screen.findByRole("button", { name: /Stop recording/ });
    click(/Stop recording/);
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
  });

  it("does not fill the field when nothing was heard", async () => {
    vi.spyOn(ipc, "transcribeAudio").mockResolvedValue("   ");
    const onText = vi.fn();
    render(<MicButton label="Root" onText={onText} />);
    click(/Speak Root/);
    await screen.findByRole("button", { name: /Stop recording/ });
    click(/Stop recording/);
    expect(await screen.findByRole("alert")).toHaveTextContent("Did not hear anything");
    expect(onText).not.toHaveBeenCalled();
  });

  it("discards the clip, and sends nothing, if you leave while recording", async () => {
    const send = vi.spyOn(ipc, "transcribeAudio").mockResolvedValue("late");
    const { unmount } = render(<MicButton label="Root" onText={() => undefined} />);
    click(/Speak Root/);
    await screen.findByRole("button", { name: /Stop recording/ });
    unmount();
    expect(send).not.toHaveBeenCalled();
    expect(track.stop).toHaveBeenCalled();
  });

  it("opens one microphone, not two, when the button is clicked twice during the permission prompt", async () => {
    let grant: (s: MediaStream) => void = () => undefined;
    const getUserMedia = vi.mocked(navigator.mediaDevices.getUserMedia);
    getUserMedia.mockReset().mockReturnValue(new Promise<MediaStream>((r) => (grant = r)));
    render(<MicButton label="Root" onText={() => undefined} />);
    click(/Speak Root/);
    click(/Speak Root/);
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    await act(async () => grant(stream));
    await screen.findByRole("button", { name: /Stop recording Root/ });
    expect(track.stop).not.toHaveBeenCalled();
  });

  it("releases the microphone if you leave while the permission prompt is open", async () => {
    let grant: (s: MediaStream) => void = () => undefined;
    vi.mocked(navigator.mediaDevices.getUserMedia)
      .mockReset()
      .mockReturnValue(new Promise<MediaStream>((r) => (grant = r)));
    const { unmount } = render(<MicButton label="Root" onText={() => undefined} />);
    click(/Speak Root/);
    unmount();
    await act(async () => grant(stream));
    expect(FakeRecorder.last).toBeNull(); // never started recording
    expect(track.stop).toHaveBeenCalled();
  });

  it("is not shown where the window has no recording support", () => {
    Reflect.deleteProperty(navigator, "mediaDevices");
    const { container } = render(<MicButton label="Root" onText={() => undefined} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("messages", () => {
  it("never echoes anything but a known reason", () => {
    expect(voiceMessage("model_missing")).toContain("scripts/fetch_stt_model.py");
    expect(voiceMessage("C:\\secret\\path")).toBe("Voice input failed.");
    expect(voiceMessage(new Error("secret"))).toBe("Voice input failed.");
  });
});
