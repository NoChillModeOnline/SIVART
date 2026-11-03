import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { reasonText } from "../lib/reasons";
import { ACTIVE, type Run } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { formatTime } from "../lib/utils";
import { StatusBadge, Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";

/** Usage stays split by how trustworthy each number is. A missing number is not zero. */
export function summariseUsage(runs: Run[]) {
  let tokens = 0;
  let measuredRuns = 0;
  let unmeasuredRuns = 0;
  let billed = 0;
  for (const run of runs) {
    const usage = run.usage;
    if (usage?.measured) {
      measuredRuns += 1;
      tokens += (usage.input_tokens ?? 0) + (usage.output_tokens ?? 0);
      billed += usage.billed_usd ?? 0;
    } else if (run.status === "succeeded" || run.status === "failed") {
      unmeasuredRuns += 1;
    }
  }
  return { tokens, measuredRuns, unmeasuredRuns, billed };
}

export function Overview() {
  const runs = usePoll(() => api.runs(20), 5000);
  const health = usePoll(api.health, 15_000);

  if (runs.error?.status === 0) {
    return <Notice tone="bad">{reasonText("unreachable")}</Notice>;
  }
  const list = runs.data ?? [];
  const active = list.filter((r) => ACTIVE.includes(r.status));
  const outputs = list.filter((r) => r.status === "succeeded").slice(0, 5);
  const usage = summariseUsage(list);

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold">Overview</h1>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Card aria-labelledby="active-title">
          <CardTitle aside={<Badge>{runs.loading ? "…" : active.length}</Badge>}>
            <span id="active-title">Active runs</span>
          </CardTitle>
          {runs.loading ? (
            <p className="text-muted">Loading…</p>
          ) : active.length === 0 ? (
            <p className="text-muted">Nothing running.</p>
          ) : (
            <ul className="flex flex-col gap-2">
              {active.map((run) => (
                <li key={run.id} className="flex items-center justify-between gap-2">
                  <Link className="underline" to={`/runs/${run.id}`}>
                    {run.skill_id}
                  </Link>
                  <StatusBadge status={run.status} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card>
          <CardTitle>Quick launch</CardTitle>
          <p className="mb-3 text-muted">Read-only report on a repository.</p>
          <Button asChild variant="primary">
            <Link to="/skills">Open project status</Link>
          </Button>
        </Card>

        <Card>
          <CardTitle>Recent outputs</CardTitle>
          {outputs.length === 0 ? (
            <p className="text-muted">No finished reports yet.</p>
          ) : (
            <ul className="flex flex-col gap-2">
              {outputs.map((run) => (
                <li key={run.id}>
                  <Link className="underline" to={`/runs/${run.id}`}>
                    {run.skill_id}
                  </Link>{" "}
                  <span className="text-muted">{formatTime(run.finished_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card>
          <CardTitle>System health</CardTitle>
          {health.error ? (
            <p className="text-muted">Health is unavailable.</p>
          ) : !health.data ? (
            <p className="text-muted">Checking…</p>
          ) : Object.keys(health.data.checks ?? {}).length === 0 ? (
            <p className="text-muted">No dependency checks are configured.</p>
          ) : (
            <ul className="flex flex-col gap-1">
              {Object.entries(health.data.checks).map(([name, state]) => (
                <li key={name} className="flex justify-between">
                  <span>{name}</span>
                  <Badge tone={state === "ok" ? "ok" : "bad"}>{state}</Badge>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card>
          <CardTitle>Recorded usage (last {list.length} runs)</CardTitle>
          <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1">
            <dt>Measured tokens</dt>
            <dd>{usage.measuredRuns === 0 ? "none measured" : usage.tokens.toLocaleString()}</dd>
            <dt>Runs without a measurement</dt>
            <dd>{usage.unmeasuredRuns}</dd>
            <dt>Billed (measured runs)</dt>
            <dd>{usage.measuredRuns === 0 ? "unavailable" : `$${usage.billed.toFixed(2)}`}</dd>
            <dt>Estimated cost</dt>
            <dd className="text-muted">not estimated</dd>
            <dt>Subscription quota</dt>
            <dd className="text-muted">unavailable</dd>
          </dl>
          <p className="mt-2 text-xs text-muted">Local runs bill $0.00. Nothing here is a bill.</p>
        </Card>

        <Card>
          <CardTitle>Coming next</CardTitle>
          <p className="text-muted">
            Approvals, automations, memory search, research and content planning are planned and
            marked Deferred in the sidebar.
          </p>
        </Card>
      </div>
    </div>
  );
}
