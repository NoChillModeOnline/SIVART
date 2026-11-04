import { create } from "zustand";

/**
 * Read text aloud with the web view's built-in speech synthesis (Windows voices, offline, no keys).
 * It speaks plain text only and never runs anything: voice is an output channel, not a control.
 */

export const MAX_SPOKEN_CHARS = 4000;
export const MIN_RATE = 0.5;
export const MAX_RATE = 2;

/** Turn a Markdown-ish report into something worth hearing: no code, links or symbols read out. */
export function speakable(text: string, max = MAX_SPOKEN_CHARS): string {
  const plain = text
    .replace(/```[\s\S]*?```/g, " Code omitted. ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "link")
    .replace(/^\s{0,3}#{1,6}\s*/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/[*_~>|]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (plain.length <= max) return plain;
  const cut = plain.slice(0, max);
  const end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("? "), cut.lastIndexOf("! "));
  return `${end > max / 2 ? cut.slice(0, end + 1) : cut} The rest is on screen.`;
}

export const clampRate = (rate: number): number =>
  Number.isFinite(rate) ? Math.min(MAX_RATE, Math.max(MIN_RATE, rate)) : 1;

const KEY = "sivart.voice";

interface Saved {
  /** Speak each finished run's report automatically. */
  autoRead: boolean;
  rate: number;
  /** A voice name from the system list; empty = the system default. */
  voice: string;
}
const DEFAULTS: Saved = { autoRead: false, rate: 1, voice: "" };

function read(): Saved {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (typeof raw !== "object" || raw === null) return DEFAULTS;
    const r = raw as Record<string, unknown>;
    return {
      autoRead: r.autoRead === true,
      rate: typeof r.rate === "number" ? clampRate(r.rate) : DEFAULTS.rate,
      voice: typeof r.voice === "string" ? r.voice.slice(0, 200) : DEFAULTS.voice,
    };
  } catch {
    return DEFAULTS; // storage blocked or corrupt: defaults, just not remembered
  }
}

interface VoiceState extends Saved {
  speaking: boolean;
  setAutoRead: (on: boolean) => void;
  setRate: (rate: number) => void;
  setVoice: (name: string) => void;
  setSpeaking: (on: boolean) => void;
}

const pick = (s: VoiceState): Saved => ({ autoRead: s.autoRead, rate: s.rate, voice: s.voice });
function save(s: Saved): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(s));
  } catch {
    // not remembered
  }
}

export const useVoiceStore = create<VoiceState>((set, get) => ({
  ...read(),
  speaking: false,
  setAutoRead: (autoRead) => {
    set({ autoRead });
    save({ ...pick(get()), autoRead });
  },
  setRate: (rate) => {
    const next = clampRate(rate);
    set({ rate: next });
    save({ ...pick(get()), rate: next });
  },
  setVoice: (voice) => {
    set({ voice });
    save({ ...pick(get()), voice });
  },
  setSpeaking: (speaking) => set({ speaking }),
}));

export const speechSupported = (): boolean =>
  typeof window !== "undefined" &&
  "speechSynthesis" in window &&
  typeof SpeechSynthesisUtterance !== "undefined";

export function stopSpeaking(): void {
  if (!speechSupported()) return;
  window.speechSynthesis.cancel();
  useVoiceStore.getState().setSpeaking(false);
}

/** Speak `text` (cleaned first), replacing anything already being said. False if nothing was spoken. */
export function speak(text: string): boolean {
  if (!speechSupported()) return false;
  const clean = speakable(text);
  if (clean === "") return false;
  const { rate, voice, setSpeaking } = useVoiceStore.getState();
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.rate = rate;
  const match = voice === "" ? undefined : window.speechSynthesis.getVoices().find((v) => v.name === voice);
  if (match !== undefined) utterance.voice = match;
  utterance.onend = () => setSpeaking(false);
  utterance.onerror = () => setSpeaking(false);
  setSpeaking(true);
  window.speechSynthesis.speak(utterance);
  return true;
}
