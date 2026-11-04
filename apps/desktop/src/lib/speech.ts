import { create } from "zustand";
import { ipc, isTauri } from "./ipc";

/**
 * Read text aloud with the web view's built-in speech synthesis (Windows voices, offline, no keys).
 * It speaks plain text only and never runs anything: voice is an output channel, not a control.
 */

export const MAX_SPOKEN_CHARS = 3000; // Chatterbox refuses more than 3000 characters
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
    .replace(/[*~]+/g, "")
    .replace(/[_>|]+/g, " ")
    .replace(/\s+/g, " ")
    .replace(/\s+([,.;:!?])/g, "$1")
    .trim();
  if (plain.length <= max) return plain;
  const tail = " The rest is on screen.";
  const room = max - tail.length; // the whole result must stay within max, or the voice server refuses it
  const cut = plain.slice(0, room);
  const end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("? "), cut.lastIndexOf("! "));
  return `${end > room / 2 ? cut.slice(0, end + 1) : cut}${tail}`;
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

/** WAV files start with "RIFF"; anything else is played as MP3. */
export function audioType(bytes: ArrayBuffer): "audio/wav" | "audio/mpeg" {
  const head = String.fromCharCode(...new Uint8Array(bytes, 0, Math.min(4, bytes.byteLength)));
  return head === "RIFF" ? "audio/wav" : "audio/mpeg";
}

// The natural voice (a local Chatterbox server, reached through the app's own backend) plays as audio.
let audio: HTMLAudioElement | null = null;
let audioUrl: string | null = null;
let request = 0; // bumped on every start and stop, so a late answer for an old request is dropped
let naturalOff = false; // the API has no speech server configured: stop asking until restart

function releaseAudio(): void {
  audio?.pause();
  audio = null;
  if (audioUrl !== null) URL.revokeObjectURL(audioUrl);
  audioUrl = null;
}

export function stopSpeaking(): void {
  request += 1;
  releaseAudio();
  if (speechSupported()) window.speechSynthesis.cancel();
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

/**
 * Speak with the natural local voice when the API offers one, and with the Windows voices when it does
 * not or fails. The text is cleaned first and only spoken; nothing here acts on it.
 */
export async function speakNatural(text: string): Promise<boolean> {
  if (naturalOff || !isTauri()) return speak(text);
  const clean = speakable(text);
  if (clean === "") return false;
  stopSpeaking();
  const mine = request;
  const { rate, setSpeaking } = useVoiceStore.getState();
  setSpeaking(true);
  try {
    const bytes = await ipc.speakText(clean);
    if (mine !== request) return true; // stopped or replaced while the audio was being made
    audioUrl = URL.createObjectURL(new Blob([bytes], { type: audioType(bytes) }));
    audio = new Audio(audioUrl);
    audio.playbackRate = rate;
    const done = () => {
      if (mine !== request) return;
      releaseAudio();
      setSpeaking(false);
    };
    audio.onended = done;
    audio.onerror = done;
    await audio.play();
    return true;
  } catch (code) {
    if (mine !== request) return true;
    releaseAudio();
    setSpeaking(false);
    if (code === "voice_off") naturalOff = true; // not configured: do not retry until the app restarts
    return speak(text); // any failure: the built-in voices still read it
  }
}

/** Test hook: forget that the natural voice was found switched off. */
export function resetNaturalVoice(): void {
  naturalOff = false;
  request += 1;
  releaseAudio();
}
