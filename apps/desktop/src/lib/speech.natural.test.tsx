import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./ipc", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./ipc")>();
  return { ...actual, isTauri: () => true };
});

import { ipc } from "./ipc";
import { audioType, resetNaturalVoice, speakNatural, stopSpeaking, useVoiceStore } from "./speech";

const builtIn: string[] = [];
const synth = { speak: vi.fn((u: { text: string }) => builtIn.push(u.text)), cancel: vi.fn(), getVoices: () => [] };

class FakeAudio {
  static last: FakeAudio | null = null;
  playbackRate = 1;
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  play = vi.fn().mockResolvedValue(undefined);
  pause = vi.fn();
  constructor(public src: string) {
    FakeAudio.last = this;
  }
}

beforeEach(() => {
  builtIn.length = 0;
  FakeAudio.last = null;
  synth.speak.mockClear();
  useVoiceStore.setState({ autoRead: false, rate: 1, voice: "", speaking: false });
  resetNaturalVoice();
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  vi.stubGlobal("SpeechSynthesisUtterance", class { rate = 1; voice = null; onend = null; onerror = null; constructor(public text: string) {} });
  vi.stubGlobal("Audio", FakeAudio);
  URL.createObjectURL = vi.fn(() => "blob:mp3");
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => {
  stopSpeaking();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, "speechSynthesis");
});

const mp3 = () => new Uint8Array([0x49, 0x44, 0x33]).buffer;

describe("audioType", () => {
  it("calls RIFF data WAV and everything else MP3, even when empty", () => {
    expect(audioType(new TextEncoder().encode("RIFF....WAVE").buffer)).toBe("audio/wav");
    expect(audioType(mp3())).toBe("audio/mpeg");
    expect(audioType(new ArrayBuffer(0))).toBe("audio/mpeg");
  });
});

describe("natural voice", () => {
  it("plays the local server's audio, at the saved rate, and not the Windows voice", async () => {
    useVoiceStore.getState().setRate(1.25);
    const make = vi.spyOn(ipc, "speakText").mockResolvedValue(mp3());
    await speakNatural("Hello **there**, see `code`");

    expect(make).toHaveBeenCalledWith("Hello there, see code"); // cleaned, never raw markup
    expect(FakeAudio.last?.src).toBe("blob:mp3");
    expect(FakeAudio.last?.playbackRate).toBe(1.25);
    expect(FakeAudio.last?.play).toHaveBeenCalled();
    expect(useVoiceStore.getState().speaking).toBe(true);
    expect(builtIn).toEqual([]);

    FakeAudio.last?.onended?.();
    expect(useVoiceStore.getState().speaking).toBe(false);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:mp3");
  });

  it("falls back to the Windows voice when the server fails", async () => {
    vi.spyOn(ipc, "speakText").mockRejectedValue("tts_failed");
    expect(await speakNatural("Report text")).toBe(true);
    expect(builtIn).toEqual(["Report text"]);
    expect(FakeAudio.last).toBeNull();
  });

  it("stops asking once the API says no speech server is configured", async () => {
    const make = vi.spyOn(ipc, "speakText").mockRejectedValue("voice_off");
    await speakNatural("one");
    await speakNatural("two");
    expect(make).toHaveBeenCalledTimes(1);
    expect(builtIn).toEqual(["one", "two"]);
  });

  it("drops audio that arrives after you pressed Stop", async () => {
    let finish: (b: ArrayBuffer) => void = () => undefined;
    vi.spyOn(ipc, "speakText").mockReturnValue(new Promise<ArrayBuffer>((r) => (finish = r)));
    const pending = speakNatural("slow report");
    expect(useVoiceStore.getState().speaking).toBe(true);
    stopSpeaking();
    finish(mp3());
    await pending;
    expect(FakeAudio.last).toBeNull();
    expect(useVoiceStore.getState().speaking).toBe(false);
  });

  it("starting a new report cancels the one still playing", async () => {
    vi.spyOn(ipc, "speakText").mockResolvedValue(mp3());
    await speakNatural("first");
    const first = FakeAudio.last;
    await speakNatural("second");
    expect(first?.pause).toHaveBeenCalled();
    expect(FakeAudio.last).not.toBe(first);
  });

  it("says nothing for blank text", async () => {
    const make = vi.spyOn(ipc, "speakText");
    expect(await speakNatural("  ")).toBe(false);
    expect(make).not.toHaveBeenCalled();
  });
});
