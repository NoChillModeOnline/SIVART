import { useCallback, useEffect, useRef, useState } from "react";
import { ipc } from "./ipc";

/**
 * Push-to-talk: click once to record, click again to stop. The clip goes through the app's own
 * backend to a local speech-to-text engine and comes back as text for you to read and edit. Nothing
 * is uploaded anywhere else, and nothing runs until you press Run yourself.
 */

export type RecorderState = "idle" | "recording" | "working";

export const MAX_RECORD_MS = 30_000;
const TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"] as const;

export const MESSAGES: Record<string, string> = {
  mic_denied: "Microphone blocked. Allow it in Windows Settings, Privacy, Microphone.",
  mic_unavailable: "No microphone is available here.",
  no_speech: "Did not hear anything. Try again, closer to the microphone.",
  voice_off: "Voice input is off. Set VOICE_STT_MODEL in .env and restart the API.",
  model_missing: "The speech model is not downloaded yet. Run scripts/fetch_stt_model.py.",
  audio_too_long: "That recording was too long. Keep it under 30 seconds.",
  audio_invalid: "Could not read that recording. Try again.",
  unsupported_media: "This window recorded audio in a format the API does not accept.",
  unauthorized: "Not signed in. Use Connect first.",
  not_connected: "Not connected. Use Connect first.",
  unreachable: "SIVART API is not reachable.",
  rate_limited: "Too many requests. Wait a minute.",
};

export const voiceMessage = (code: unknown): string =>
  MESSAGES[typeof code === "string" ? code : ""] ?? "Voice input failed.";

export const micAvailable = (): boolean =>
  typeof navigator !== "undefined" &&
  typeof navigator.mediaDevices?.getUserMedia === "function" &&
  typeof MediaRecorder !== "undefined";

const pickType = (): string | undefined => TYPES.find((t) => MediaRecorder.isTypeSupported(t));

export function useRecorder(onText: (text: string) => void) {
  const [state, setState] = useState<RecorderState>("idle");
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const live = useRef(true);
  const starting = useRef(false); // true while the permission prompt is open
  const onTextRef = useRef(onText);
  onTextRef.current = onText;

  const release = useCallback(() => {
    clearTimeout(timer.current);
    recorder.current?.stream.getTracks().forEach((t) => t.stop());
    recorder.current = null;
  }, []);

  useEffect(
    () => () => {
      live.current = false;
      // Leaving the screen discards the clip: it is never sent.
      const r = recorder.current;
      if (r !== null && r.state !== "inactive") r.ondataavailable = r.onstop = null;
      if (r !== null && r.state !== "inactive") r.stop();
      release();
    },
    [release],
  );

  const stop = useCallback(() => {
    if (recorder.current?.state === "recording") recorder.current.stop();
  }, []);

  const start = useCallback(async () => {
    if (recorder.current !== null || starting.current) return; // a second click must not open a second mic
    setError(null);
    if (!micAvailable()) return setError(voiceMessage("mic_unavailable"));
    let stream: MediaStream;
    starting.current = true;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      return setError(voiceMessage("mic_denied"));
    } finally {
      starting.current = false;
    }
    if (!live.current) {
      stream.getTracks().forEach((t) => t.stop()); // left the screen during the permission prompt
      return;
    }
    const type = pickType();
    const chunks: Blob[] = [];
    const r = new MediaRecorder(stream, type === undefined ? undefined : { mimeType: type });
    recorder.current = r;
    r.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);
    r.onstop = () => {
      release();
      if (!live.current) return;
      const mediaType = (r.mimeType || type || "audio/webm").split(";")[0] ?? "audio/webm";
      setState("working");
      void new Blob(chunks, { type: mediaType })
        .arrayBuffer()
        .then((buf) => ipc.transcribeAudio(new Uint8Array(buf), r.mimeType || type || mediaType))
        .then((text) => {
          if (!live.current) return;
          if (text.trim() === "") setError(voiceMessage("no_speech"));
          else onTextRef.current(text.trim());
        })
        .catch((code: unknown) => live.current && setError(voiceMessage(code)))
        .finally(() => live.current && setState("idle"));
    };
    r.start();
    setState("recording");
    timer.current = setTimeout(stop, MAX_RECORD_MS);
  }, [release, stop]);

  const toggle = useCallback(() => {
    if (state === "idle") void start();
    else if (state === "recording") stop();
  }, [state, start, stop]);

  return { state, error, toggle };
}
