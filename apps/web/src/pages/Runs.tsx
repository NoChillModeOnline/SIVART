import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { reasonText, routingText } from "../lib/reasons";
import { ACTIVE, TERMINAL, type Artifact, type Run } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { formatTime } from "../lib/utils";
import { useFocus } from "../state/focus";
import { StatusBadge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";
import { WorkerNotice } from "../components/WorkerStatus";

function usageText(run: Run): string {
  const usage = run.usage;
  if (!usage) return "not recorded yet";
  if (!usage.measured) return usage.note ?? "not measured";
  const tokens = (usage.input_tokens ?? 0) + (usage.output_tokens ?? 0);
  const billed = usage.billed_usd == null ? "billing unknown" : `$${usage.billed_usd.toFixed(2)} billed`;
  return `${tokens.toLocaleString()} tokens (measured), ${billed}`;
}

/** Reports can echo repo-authored text, so they are shown as plain text and never as HTML. */
function ArtifactViewer({ artifact }: { artifact: Artifact }) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState("");
  const name = artifact.relpath.split("/").pop() ?? artifact.relpath;

  const open = async () => {
    setError("");
    try {
      setText(await api.artifactText(artifact.id));
    } catch (caught: unknown) {
      if (caught instanceof ApiError && caught.detail === "artifact_modified") {
        setError("This file changed after it was saved, so it will not be shown.");
      } else if (caught instanceof ApiError && caught.status === 404) {
        setError("This file was removed to save space. The run record and its hash are kept.");
      } else {
        setError("Could not load this file.");
      }
    }
  };

  return (
    <li className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono">{name}</span>
        <Button size="sm" onClick={() => void open()}>
          {text === null ? "View" : "Reload"}
        </Button>
      </div>
      {error && <Notice tone="bad">{error}</Notice>}
      {text !== null && (
        <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border border-border bg-bg/60 p-3 font-mono text-xs">
          {text}
        </pre>
      )}
    </li>
  );
}

function RunDetailView({ id }: { id: string }) {
  const { setRunId } = useFocus();
  const detail = usePoll(() => api.run(id), 2000);
  const [cancelError, setCancelError] = useState("");

  useEffect(() => {
    setRunId(id);
  }, [id, setRunId]);

  if (detail.error?.status === 404) return <Notice tone="bad">{reasonText("unknown_run")}</Notice>;
  if (detail.error && !detail.data) return <Notice tone="bad">{reasonText(detail.error.detail)}</Notice>;
  if (!detail.data) return <p className="text-muted">Loading run…</p>;
  const { run, artifacts } = detail.data;
  const failure = run.status === "failed" ? run.error_type : null;

  const cancel = async () => {
    setCancelError("");
    try {
      await api.cancel(run.id);
      detail.reload();
    } catch {
      setCancelError("Could not cancel this run.");
    }
  };

  return (
    <Card aria-label={`Run ${run.id}`}>
      <CardTitle aside={<StatusBadge status={run.status} />}>{run.skill_id}</CardTitle>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
        <dt className="text-muted">Run</dt>
        <dd className="font-mono text-xs">{run.id}</dd>
        <dt className="text-muted">Input</dt>
        <dd className="break-all font-mono text-xs">{JSON.stringify(run.input)}</dd>
        <dt className="text-muted">Created</dt>
        <dd>{formatTime(run.created_at)}</dd>
        <dt className="text-muted">Finished</dt>
        <dd>{formatTime(run.finished_at)}</dd>
        <dt className="text-muted">Provider</dt>
        <dd>
          {run.provider ?? "not chosen yet"}
          {run.routing_reason && <span className="text-muted"> ({routingText(run.routing_reason)})</span>}
        </dd>
        <dt className="text-muted">Usage</dt>
        <dd>{usageText(run)}</dd>
      </dl>
      {failure && (
        <div className="mt-3">
          <Notice tone="bad">
            Failed: {failure}. See the activity panel for the reason.
          </Notice>
        </div>
      )}
      {ACTIVE.includes(run.status) && (
        <div className="mt-3 flex items-center gap-3">
          <Button variant="secondary" onClick={() => void cancel()} disabled={run.status === "cancelling"}>
            {run.status === "cancelling" ? "Cancelling…" : "Cancel run"}
          </Button>
          {cancelError && <span role="alert" className="text-bad">{cancelError}</span>}
        </div>
      )}
      <h3 className="mb-2 mt-4 text-sm font-semibold">Artifacts</h3>
      {artifacts.length === 0 ? (
        <p className="text-muted">
          {TERMINAL.includes(run.status) ? "This run saved no files." : "Nothing saved yet."}
        </p>
      ) : (
        <ul className="flex flex-col gap-3">
          {artifacts.map((artifact) => (
            <ArtifactViewer key={artifact.id} artifact={artifact} />
          ))}
        </ul>
      )}
    </Card>
  );
}

export function Runs() {
  const { id } = useParams();
  const runs = usePoll(() => api.runs(50), 3000);

  if (runs.error && !runs.data) return <Notice tone="bad">{reasonText(runs.error.detail)}</Notice>;

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-3xl">Runs</h1>
      {(runs.data ?? []).some((run) => run.status === "queued") && <WorkerNotice />}
      <div className="grid gap-4 xl:grid-cols-[minmax(16rem,22rem)_1fr]">
        <div>
          {runs.loading ? (
            <p className="text-muted">Loading runs…</p>
          ) : (runs.data ?? []).length === 0 ? (
            <p className="text-muted">
              No runs yet. Start one from <Link className="underline" to="/skills">Skills</Link>.
            </p>
          ) : (
            <ul className="flex flex-col gap-2" aria-label="Recent runs">
              {(runs.data ?? []).map((run) => (
                <li key={run.id}>
                  <Link
                    to={`/runs/${run.id}`}
                    aria-current={run.id === id ? "page" : undefined}
                    className="glass flex items-center justify-between gap-2 p-3 transition-shadow hover:border-accent/50 aria-[current=page]:border-accent aria-[current=page]:shadow-[0_0_28px_-10px_var(--glow)]"
                  >
                    <span>
                      <span className="block font-medium">{run.skill_id}</span>
                      <span className="text-xs text-muted">{formatTime(run.created_at)}</span>
                    </span>
                    <StatusBadge status={run.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          {id ? <RunDetailView key={id} id={id} /> : <p className="text-muted">Select a run to see its details.</p>}
        </div>
      </div>
    </div>
  );
}
