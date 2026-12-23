import { useCallback, useEffect, useRef, useState } from "react";
import { ipc } from "../../lib/ipc";
import { reasonText } from "../../lib/reasons";
import { STAGES, type LocalModel, type LocalModels, type Stage } from "../../lib/types";
import { useConnectionStore } from "../../store/useConnectionStore";
import { Frame } from "../ui/frame";

const LABELS: Record<LocalModel["runtime"], string> = {
  ollama: "Ollama",
  lmstudio: "LM Studio",
  llamacpp: "llama.cpp",
  jan: "Jan",
};

const STAGE_LABELS: Record<Stage, string> = {
  SCANNER: "Scanner",
  PLANNER: "Planner",
  WORKER: "Worker",
  AUDITOR: "Auditor",
};

const RETRY_MS = 5_000;

const reason = (e: unknown) => (typeof e === "string" ? e : "unknown");

const key = (m: LocalModel) => `${m.runtime}/${m.model}`;

const same = (a: LocalModel | null, b: LocalModel) => a !== null && a.runtime === b.runtime && a.model === b.model;

/** Which local model run summaries use: automatic (the first Ollama model) or one the owner picks. */
export function ModelChooser() {
  const [models, setModels] = useState<LocalModels | null>(null);
  const [error, setError] = useState<string | null>(null);

  const connected = useConnectionStore((s) => s.status === "connected");
  const newest = useRef(0); // only the latest request may update the panel

  const apply = useCallback((next: Promise<LocalModels>) => {
    const id = ++newest.current;
    next
      .then((m) => {
        if (id !== newest.current) return;
        setModels(m);
        setError(null);
      })
      .catch((e: unknown) => {
        if (id === newest.current) setError(reason(e));
      });
  }, []);

  // The window opens before sign-in finishes, and Ollama can start after SIVART, so one request is
  // not enough: ask again on connect, and keep asking while connected with nothing to show.
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const retry = () => {
      if (connected) timer = setTimeout(load, RETRY_MS);
    };
    const load = () => {
      const id = ++newest.current;
      ipc
        .localModels()
        .then((m) => {
          if (!live || id !== newest.current) return;
          setModels(m);
          setError(null);
          if (m.detected.length === 0) retry();
        })
        .catch((e: unknown) => {
          if (!live || id !== newest.current) return;
          setError(reason(e));
          retry();
        });
    };
    load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [connected]);

  const detected = models?.detected ?? [];
  const disabled = models === null;
  return (
    <Frame title="Local model" accent="planner" order={2} className="h-auto min-h-0 shrink" bodyClassName="space-y-1 p-3 text-xs">
      {error !== null && (
        <p role="alert" className="text-worker">
          {reasonText(error)}
        </p>
      )}
      {models?.pinned === true && <p className="text-zinc-400">"Automatic" uses OLLAMA_MODEL from .env.</p>}
      {models !== null && detected.length === 0 && <p className="text-zinc-400">No local model found.</p>}
      {detected.length > 0 && (
        <fieldset disabled={disabled} className="space-y-0.5">
          <legend className="sr-only">Local model</legend>
          <label className="flex items-center gap-2">
            <input
              type="radio"
              name="local-model"
              checked={models?.selected === null}
              onChange={() => apply(ipc.clearLocalModel())}
            />
            Automatic
          </label>
          {detected.map((m) => (
            <label key={`${m.runtime}/${m.model}`} className="flex items-center gap-2">
              <input
                type="radio"
                name="local-model"
                checked={same(models?.selected ?? null, m)}
                onChange={() => apply(ipc.chooseLocalModel(m))}
              />
              <span className="min-w-0 flex-1 truncate font-mono">{m.model}</span>
              <span className="text-zinc-400">{LABELS[m.runtime]}</span>
            </label>
          ))}
        </fieldset>
      )}
      {detected.length > 0 && models?.stages !== undefined && (
        <fieldset className="min-w-0 space-y-1 border-t border-line pt-2">
          <legend className="text-zinc-400">Per pipeline stage</legend>
          {STAGES.map((stage) => {
            const picked = models.stages?.[stage] ?? null;
            return (
              <label key={stage} className="flex items-center gap-2">
                <span className="w-16">{STAGE_LABELS[stage]}</span>
                <select
                  className="min-w-0 flex-1 rounded border border-line bg-pane px-1 py-0.5 font-mono"
                  value={picked === null ? "" : key(picked)}
                  onChange={(e) => {
                    const next = detected.find((m) => key(m) === e.target.value);
                    apply(next === undefined ? ipc.clearLocalModel(stage) : ipc.chooseLocalModel(next, stage));
                  }}
                >
                  <option value="">Same as above</option>
                  {detected.map((m) => (
                    <option key={key(m)} value={key(m)}>
                      {m.model} ({LABELS[m.runtime]})
                    </option>
                  ))}
                </select>
              </label>
            );
          })}
        </fieldset>
      )}
    </Frame>
  );
}
