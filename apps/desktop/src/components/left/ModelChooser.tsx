import { useCallback, useEffect, useState } from "react";
import { ipc } from "../../lib/ipc";
import { reasonText } from "../../lib/reasons";
import type { LocalModel, LocalModels } from "../../lib/types";
import { Frame } from "../ui/frame";

const LABELS: Record<LocalModel["runtime"], string> = {
  ollama: "Ollama",
  lmstudio: "LM Studio",
  llamacpp: "llama.cpp",
  jan: "Jan",
};

const same = (a: LocalModel | null, b: LocalModel) => a !== null && a.runtime === b.runtime && a.model === b.model;

/** Which local model run summaries use: automatic (the first Ollama model) or one the owner picks. */
export function ModelChooser() {
  const [models, setModels] = useState<LocalModels | null>(null);
  const [error, setError] = useState<string | null>(null);

  const apply = useCallback((next: Promise<LocalModels>) => {
    next
      .then((m) => {
        setModels(m);
        setError(null);
      })
      .catch((e: unknown) => setError(typeof e === "string" ? e : "unknown"));
  }, []);

  useEffect(() => apply(ipc.localModels()), [apply]);

  const detected = models?.detected ?? [];
  const disabled = models === null || models.pinned;
  return (
    <Frame title="Local model" accent="planner" order={2} className="h-auto min-h-0 shrink" bodyClassName="space-y-1 p-3 text-xs">
      {error !== null && (
        <p role="alert" className="text-worker">
          {reasonText(error)}
        </p>
      )}
      {models?.pinned === true && <p className="text-zinc-400">OLLAMA_MODEL in .env decides this.</p>}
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
    </Frame>
  );
}
