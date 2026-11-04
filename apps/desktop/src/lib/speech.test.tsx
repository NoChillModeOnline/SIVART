import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clampRate, MAX_SPOKEN_CHARS, speak, speakable, speechSupported, stopSpeaking, useVoiceStore,
} from "./speech";

interface FakeUtterance {
  text: string;
  rate: number;
  voice: unknown;
  onend: (() => void) | null;
  onerror: (() => void) | null;
}

const spoken: FakeUtterance[] = [];
const synth = {
  speak: vi.fn((u: FakeUtterance) => spoken.push(u)),
  cancel: vi.fn(),
  getVoices: vi.fn(() => [{ name: "Test Voice" }]),
};

beforeEach(() => {
  spoken.length = 0;
  synth.speak.mockClear();
  synth.cancel.mockClear();
  useVoiceStore.setState({ autoRead: false, rate: 1, voice: "", speaking: false });
  localStorage.clear();
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  vi.stubGlobal(
    "SpeechSynthesisUtterance",
    class {
      rate = 1;
      voice: unknown = null;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(public text: string) {}
    },
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(window, "speechSynthesis");
});

describe("speakable", () => {
  it("drops code, links and markdown symbols so they are not read out", () => {
    const out = speakable("# Title\n- item with `code`\n```\nsecret()\n```\nSee [docs](https://x.io/a) or https://y.io now **bold**");
    expect(out).toBe("Title item with code Code omitted. See docs or link now bold");
    expect(out).not.toContain("secret");
    expect(out).not.toContain("http");
  });

  it("cuts a long report at a sentence and says the rest is on screen", () => {
    const text = `${"A short sentence. ".repeat(600)}`;
    const out = speakable(text);
    expect(out.length).toBeLessThanOrEqual(MAX_SPOKEN_CHARS);
    expect(out.endsWith("The rest is on screen.")).toBe(true);
  });

  it("stays within the limit even with no sentence to cut at", () => {
    const out = speakable("x".repeat(4000));
    expect(out.length).toBeLessThanOrEqual(MAX_SPOKEN_CHARS);
    expect(out.endsWith("The rest is on screen.")).toBe(true);
  });

  it("returns an empty string for nothing worth saying", () => {
    expect(speakable("   \n ```x``` ".replace("```x```", ""))).toBe("");
  });
});

describe("speaking", () => {
  it("speaks the cleaned text at the saved rate and tracks the speaking flag", () => {
    useVoiceStore.getState().setRate(1.5);
    expect(speak("Hello **there**")).toBe(true);
    expect(spoken[0]?.text).toBe("Hello there");
    expect(spoken[0]?.rate).toBe(1.5);
    expect(useVoiceStore.getState().speaking).toBe(true);
    spoken[0]?.onend?.();
    expect(useVoiceStore.getState().speaking).toBe(false);
  });

  it("replaces whatever was being said, and picks the named voice when it exists", () => {
    useVoiceStore.getState().setVoice("Test Voice");
    speak("one");
    expect(synth.cancel).toHaveBeenCalledTimes(1);
    expect(spoken[0]?.voice).toEqual({ name: "Test Voice" });
  });

  it("stop cancels and clears the flag", () => {
    speak("one");
    stopSpeaking();
    expect(synth.cancel).toHaveBeenCalledTimes(2);
    expect(useVoiceStore.getState().speaking).toBe(false);
  });

  it("an error ends the speaking state instead of leaving it stuck", () => {
    speak("one");
    spoken[0]?.onerror?.();
    expect(useVoiceStore.getState().speaking).toBe(false);
  });

  it("speaks nothing for empty text, and does nothing where speech is unavailable", () => {
    expect(speak("  \n  ")).toBe(false);
    Reflect.deleteProperty(window, "speechSynthesis");
    expect(speechSupported()).toBe(false);
    expect(speak("hi")).toBe(false);
    expect(() => stopSpeaking()).not.toThrow();
  });
});

describe("settings", () => {
  it("clamps the rate and remembers the choices", () => {
    expect(clampRate(9)).toBe(2);
    expect(clampRate(0)).toBe(0.5);
    expect(clampRate(Number.NaN)).toBe(1);
    useVoiceStore.getState().setAutoRead(true);
    useVoiceStore.getState().setRate(100);
    expect(JSON.parse(localStorage.getItem("sivart.voice") ?? "{}")).toEqual({ autoRead: true, rate: 2, voice: "" });
  });
});
