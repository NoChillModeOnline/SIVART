import { Loader2, Mic, Square } from "lucide-react";
import { micAvailable, useRecorder } from "../lib/useRecorder";
import { cn } from "../lib/utils";

/** Click to dictate into a field, click again to stop. Hidden where there is no microphone support. */
export function MicButton({ label, onText }: { label: string; onText: (text: string) => void }) {
  const { state, error, toggle } = useRecorder(onText);
  if (!micAvailable()) return null;
  const recording = state === "recording";
  return (
    <>
      <button
        type="button"
        onClick={toggle}
        disabled={state === "working"}
        aria-label={recording ? `Stop recording ${label}` : `Speak ${label}`}
        aria-pressed={recording}
        title={recording ? "Stop recording" : "Speak instead of typing"}
        className={cn(
          "mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded border border-line bg-canvas text-zinc-300 hover:bg-zinc-800 disabled:opacity-60",
          recording && "border-fault text-fault",
        )}
      >
        {state === "working" ? <Loader2 size={14} className="animate-spin" /> : recording ? <Square size={14} /> : <Mic size={14} />}
      </button>
      {error !== null && (
        <span role="alert" className="mt-1 basis-full text-xs text-fault">
          {error}
        </span>
      )}
    </>
  );
}
