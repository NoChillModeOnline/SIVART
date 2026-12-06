import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { reasonText } from "../lib/reasons";
import { readStored, writeStored } from "../lib/storage";
import type { Skill } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { useFocus } from "../state/focus";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";

type Values = Record<string, string>;

function loadDraft(skillId: string): Values {
  try {
    const raw = readStored("session", `draft:${skillId}`);
    return raw ? (JSON.parse(raw) as Values) : {};
  } catch {
    return {};
  }
}

function SkillForm({ skill }: { skill: Skill }) {
  const navigate = useNavigate();
  const { setRunId } = useFocus();
  const properties = Object.entries(skill.input_schema.properties ?? {});
  const required = new Set(skill.input_schema.required ?? []);
  const [values, setValues] = useState<Values>(() => loadDraft(skill.id));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const update = (name: string, value: string) => {
    const next = { ...values, [name]: value };
    setValues(next);
    writeStored("session", `draft:${skill.id}`, JSON.stringify(next)); // unsent draft only
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const run = await api.createRun(skill.id, values);
      setRunId(run.id);
      navigate(`/runs/${run.id}`);
    } catch (caught: unknown) {
      setError(caught instanceof ApiError ? reasonText(caught.detail) : reasonText("unreachable"));
      setBusy(false);
    }
  };

  const unsupported = properties.filter(([, spec]) => spec.type !== "string");
  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-3">
      {properties.map(([name, spec]) =>
        spec.type === "string" ? (
          <label key={name} className="flex flex-col gap-1">
            <span>
              {spec.title ?? name}
              {required.has(name) && <span aria-hidden="true"> *</span>}
            </span>
            <input
              value={values[name] ?? ""}
              onChange={(event) => update(name, event.target.value)}
              required={required.has(name)}
              spellCheck={false}
              placeholder="Path inside an approved root"
              className="rounded-lg border border-border bg-panel-2/70 px-3 py-2 backdrop-blur font-mono"
            />
            {spec.description && <span className="text-xs text-muted">{spec.description}</span>}
          </label>
        ) : null,
      )}
      {unsupported.length > 0 && (
        <Notice tone="warn">
          This form cannot edit: {unsupported.map(([name]) => name).join(", ")}.
        </Notice>
      )}
      {error && <Notice tone="bad">{error}</Notice>}
      <div>
        <Button type="submit" variant="primary" disabled={busy || unsupported.length > 0}>
          {busy ? "Starting…" : "Run"}
        </Button>
      </div>
    </form>
  );
}

export function Skills() {
  const skills = usePoll(api.skills, 60_000);
  const [selected, setSelected] = useState<string | null>(null);

  if (skills.error && !skills.data) return <Notice tone="bad">{reasonText(skills.error.detail)}</Notice>;
  if (skills.loading) return <p className="text-muted">Loading skills…</p>;
  const list = skills.data ?? [];
  if (list.length === 0) return <p className="text-muted">No skills are registered.</p>;
  const active = list.find((s) => s.id === selected) ?? list.find((s) => s.id === "project-status") ?? list[0];

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-3xl">Skills</h1>
      <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
        <ul className="flex flex-col gap-2" aria-label="Registered skills">
          {list.map((skill) => (
            <li key={skill.id}>
              <button
                type="button"
                onClick={() => setSelected(skill.id)}
                aria-pressed={skill.id === active?.id}
                className="glass w-full p-3 text-left transition-shadow hover:border-accent/50 cursor-pointer aria-pressed:border-accent aria-pressed:shadow-[0_0_28px_-10px_var(--glow)]"
              >
                <span className="flex items-center justify-between gap-2">
                  <span className="font-medium">{skill.id}</span>
                  <Badge tone={skill.risk_tier === "read" ? "ok" : "warn"}>{skill.risk_tier}</Badge>
                </span>
                <span className="text-muted">{skill.description}</span>
              </button>
            </li>
          ))}
        </ul>
        {active && (
          <Card>
            <CardTitle aside={<Badge>v{active.version}</Badge>}>{active.id}</CardTitle>
            <p className="mb-3 text-muted">{active.description}</p>
            <dl className="mb-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs text-muted">
              <dt>Side effects</dt>
              <dd>{active.risk_tier === "read" ? "none (read-only)" : active.risk_tier}</dd>
              <dt>Approval</dt>
              <dd>{active.approval_required ? "required" : "not required"}</dd>
              <dt>Time limit</dt>
              <dd>{active.timeout_seconds}s</dd>
            </dl>
            {active.id === "meeting-prep" ? (
              <Link className="underline" to="/calendar">Prepare from Calendar</Link>
            ) : (
              <SkillForm key={active.id} skill={active} />
            )}
          </Card>
        )}
      </div>
    </div>
  );
}
