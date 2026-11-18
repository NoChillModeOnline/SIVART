import * as Dialog from "@radix-ui/react-dialog";
import { Play } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { isRecord } from "../lib/guards";
import { ipc } from "../lib/ipc";
import { useAgentStore } from "../store/useAgentStore";
import { useToolStore } from "../store/useToolStore";
import { useUiStore } from "../store/useUiStore";
import { pushChunk } from "../store/useTerminalStore";
import { MicButton } from "./MicButton";
import { Button } from "./ui/button";

interface FieldSpec {
  name: string;
  type: "string" | "number" | "boolean";
  title: string;
  required: boolean;
}

/** Fields from a skill's JSON schema. Only flat string/number/boolean inputs are offered. */
export function fieldsFor(schema: unknown): FieldSpec[] {
  if (!isRecord(schema) || !isRecord(schema.properties)) return [];
  const required = Array.isArray(schema.required) ? schema.required.filter((r) => typeof r === "string") : [];
  // The schema comes from the API, so every property is checked rather than assumed to be an object.
  return Object.entries(schema.properties).flatMap(([name, p]): FieldSpec[] => {
    if (!isRecord(p)) return [];
    const type = p.type === "integer" || p.type === "number" ? "number" : p.type === "boolean" ? "boolean" : "string";
    return [{ name, type, title: typeof p.title === "string" ? p.title : name, required: required.includes(name) }];
  });
}

const MESSAGES: Record<string, string> = {
  invalid_input: "The skill rejected that input.",
  not_found: "Unknown skill.",
  unauthorized: "Not signed in. Use Connect first.",
  not_connected: "Not connected. Use Connect first.",
  unreachable: "SIVART API is not reachable.",
  rate_limited: "Too many requests. Wait a minute.",
};

const isPath = (name: string) => /path|repo|root|dir/i.test(name);

export function RunDialog() {
  const open = useUiStore((s) => s.runDialogOpen);
  const setOpen = useUiStore((s) => s.setRunDialogOpen);
  const servers = useToolStore((s) => s.servers);
  const projectPath = useAgentStore((s) => s.projectPath);
  const setProjectPath = useAgentStore((s) => s.setProjectPath);
  // The API's skills arrive as the tools of the "sivart-api" server.
  const skills = servers["sivart-api"]?.tools ?? [];
  const [chosen, setChosen] = useState<string | null>(null);
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const skill = skills.find((t) => t.name === chosen) ??
    skills.find((t) => t.name === "project-status") ?? skills[0];
  const fields = useMemo(() => fieldsFor(skill?.schema), [skill]);

  const valueOf = (f: FieldSpec): string | boolean =>
    values[f.name] ?? (f.type === "boolean" ? false : isPath(f.name) ? projectPath : "");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (skill === undefined || busy) return;
    const input: Record<string, unknown> = {};
    for (const f of fields) {
      const v = valueOf(f);
      if (f.type === "boolean") input[f.name] = v === true;
      else if (typeof v === "string" && v.trim() !== "") input[f.name] = f.type === "number" ? Number(v) : v.trim();
      else if (f.required) return setError(`${f.title} is required.`);
    }
    setBusy(true);
    setError(null);
    try {
      const handle = await ipc.spawnSubagent({ skill_id: skill.name, input });
      pushChunk({ run_id: handle.run_id, stream: "stdout", text: `[run] started ${skill.name} (${handle.run_id.slice(0, 8)})\r\n` });
      const path = fields.find((f) => isPath(f.name));
      const given = path === undefined ? undefined : input[path.name];
      if (typeof given === "string") setProjectPath(given);
      setValues({});
      setOpen(false);
    } catch (err) {
      setError(MESSAGES[typeof err === "string" ? err : ""] ?? "Could not start the run.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/70" />
        <Dialog.Content className="pop-in fixed z-[1001] top-1/2 left-1/2 w-[26rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-line bg-pane p-4 shadow-2xl">
          <Dialog.Title className="text-sm font-semibold">Start a run</Dialog.Title>
          <Dialog.Description className="mt-1 text-xs text-zinc-400">
            Runs a registered skill through the API. The API checks the input and the path.
          </Dialog.Description>
          {skills.length === 0 ? (
            <p className="mt-3 text-xs text-zinc-400" role="note">
              No skills yet. Connect to the API first.
            </p>
          ) : (
            <form onSubmit={(e) => void submit(e)} className="mt-3 space-y-3">
              <label className="block text-xs">
                <span className="text-zinc-400">Skill</span>
                <select
                  aria-label="Skill"
                  value={skill?.name ?? ""}
                  onChange={(e) => {
                    setChosen(e.target.value);
                    setValues({});
                  }}
                  className="mt-1 block w-full rounded border border-line bg-canvas p-1.5"
                >
                  {skills.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </label>
              {skill !== undefined && <p className="text-xs text-zinc-400">{skill.description}</p>}
              {fields.map((f) => (
                <label key={f.name} className="block text-xs">
                  <span className="text-zinc-400">
                    {f.title}
                    {f.required && " *"}
                  </span>
                  {f.type === "boolean" ? (
                    <input
                      type="checkbox"
                      className="ml-2"
                      checked={valueOf(f) === true}
                      onChange={(e) => setValues({ ...values, [f.name]: e.target.checked })}
                    />
                  ) : (
                    <span className="flex flex-wrap items-start gap-1.5">
                      <input
                        type={f.type === "number" ? "number" : "text"}
                        aria-label={f.title}
                        value={String(valueOf(f))}
                        onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
                        className="mt-1 block min-w-0 flex-1 rounded border border-line bg-canvas p-1.5 font-mono"
                      />
                      {f.type === "string" && (
                        <MicButton label={f.title} onText={(text) => setValues((v) => ({ ...v, [f.name]: text }))} />
                      )}
                    </span>
                  )}
                </label>
              ))}
              {error !== null && (
                <p role="alert" className="text-xs text-fault">
                  {error}
                </p>
              )}
              <div className="flex justify-end gap-2">
                <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                  Cancel
                </Button>
                <Button type="submit" variant="primary" disabled={busy}>
                  <Play size={13} /> {busy ? "Starting..." : "Run"}
                </Button>
              </div>
            </form>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
