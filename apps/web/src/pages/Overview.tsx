import { Link } from "react-router-dom";
import { useState } from "react";
import { api } from "../lib/api";
import { reasonText } from "../lib/reasons";
import { mergeRows, soonestFirst } from "../lib/approvals";
import { ACTIVE, type ApprovalRequest, type Run } from "../lib/types";
import { usePoll } from "../lib/usePoll";
import { cn, formatTime } from "../lib/utils";
import { StatusBadge, Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";
import { ApprovalRow, useNow } from "./Approvals";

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

function Stat({
  label,
  value,
  live = false,
  tone,
}: {
  label: string;
  value: string;
  live?: boolean;
  tone?: "ok" | "bad";
}) {
  return (
    <div className="px-5">
      <dt className="text-sm text-muted">{label}</dt>
      <dd
        className={cn(
          "mt-0.5 flex items-center gap-2 font-mono text-3xl font-semibold",
          tone === "ok" && "text-ok",
          tone === "bad" && "text-bad",
        )}
      >
        {live && <span aria-hidden="true" className="live-dot text-accent" />}
        {value}
      </dd>
    </div>
  );
}

/** A ledger, not a card: one row per run, so a long list stays scannable. */
function RunLedger({ title, runs, empty }: { title: string; runs: Run[]; empty: string }) {
  return (
    <section aria-label={title}>
      <h2 className="mb-2 text-xl">{title}</h2>
      {runs.length === 0 ? (
        <p className="text-muted">{empty}</p>
      ) : (
        <ul className="glass divide-y divide-border/70 px-4 py-1">
          {runs.map((run) => (
            <li key={run.id} className="flex items-center justify-between gap-3 py-2">
              <Link className="font-mono text-sm underline-offset-4 hover:underline" to={`/runs/${run.id}`}>
                {run.skill_id}
              </Link>
              <span className="flex items-center gap-3">
                <span className="font-mono text-xs text-muted">{formatTime(run.finished_at ?? run.started_at)}</span>
                <StatusBadge status={run.status} />
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function Overview() {
  const runs = usePoll(() => api.runs(20), 5000);
  const health = usePoll(api.health, 15_000);
  const approvals = usePoll(() => api.approvals("pending"), 5000);
  // A request decided here stays on screen with the status the API returned, as on the Approvals page.
  const [local, setLocal] = useState<Record<string, ApprovalRequest>>({});
  const now = useNow();

  if (runs.error?.status === 0) {
    return <Notice tone="bad">{reasonText("unreachable")}</Notice>;
  }
  const list = runs.data ?? [];
  const active = list.filter((r) => ACTIVE.includes(r.status));
  const outputs = list.filter((r) => r.status === "succeeded").slice(0, 5);
  const usage = summariseUsage(list);
  const slips = soonestFirst(mergeRows(approvals.data ?? [], local, "pending"));
  const waiting = slips.filter((r) => r.status === "pending").length;
  const checks = Object.values(health.data?.checks ?? {});
  const allHealthy = checks.every((state) => state === "ok");
  const checkSummary = !health.data
    ? "…"
    : checks.length === 0
      ? "—"
      : `${checks.filter((state) => state === "ok").length} of ${checks.length}`;

  return (
    <div className="flex max-w-6xl flex-col gap-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-4xl">Overview</h1>
          <p className="mt-1 text-lg text-muted">
            {approvals.loading
              ? "Checking for requests…"
              : waiting === 0
                ? "Nothing is waiting on you"
                : `${waiting} waiting on you`}
          </p>
        </div>
        <Button asChild variant="primary">
          <Link to="/skills">Open project status</Link>
        </Button>
      </header>

      <dl className="glass grid grid-cols-3 divide-x divide-border/70 py-4" aria-label="Status at a glance">
        <Stat label="Running now" value={runs.loading ? "…" : String(active.length)} live={active.length > 0} />
        <Stat label="Checks passing" value={checkSummary} tone={allHealthy ? "ok" : "bad"} />
        <Stat label="Finished recently" value={runs.loading ? "…" : String(outputs.length)} />
      </dl>

      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-10 xl:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="flex flex-col gap-8">
          {slips.length > 0 && (
            <ul className="grid gap-4" aria-label="Requests waiting for approval">
              {slips.map((item) => (
                <ApprovalRow
                  key={item.id}
                  item={item}
                  now={now}
                  onDecided={(r) => {
                    setLocal((prev) => ({ ...prev, [r.id]: r }));
                    approvals.reload();
                  }}
                />
              ))}
            </ul>
          )}
          <RunLedger
            title="Active runs"
            runs={runs.loading ? [] : active}
            empty={runs.loading ? "Loading…" : "Nothing running."}
          />
          <RunLedger title="Recent outputs" runs={outputs} empty="No finished reports yet." />
        </div>

        <aside className="flex flex-col gap-4" aria-label="System">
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
                  <li key={name} className="flex items-center justify-between">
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
              <dd className="font-mono text-sm">
                {usage.measuredRuns === 0 ? "none measured" : usage.tokens.toLocaleString()}
              </dd>
              <dt>Runs without a measurement</dt>
              <dd className="font-mono text-sm">{usage.unmeasuredRuns}</dd>
              <dt>Billed (measured runs)</dt>
              <dd className="font-mono text-sm">
                {usage.measuredRuns === 0 ? "unavailable" : `$${usage.billed.toFixed(2)}`}
              </dd>
              <dt>Estimated cost</dt>
              <dd className="text-muted">not estimated</dd>
              <dt>Subscription quota</dt>
              <dd className="text-muted">unavailable</dd>
            </dl>
            <p className="mt-2 text-xs text-muted">Local runs bill $0.00. Nothing here is a bill.</p>
          </Card>
        </aside>
      </div>
    </div>
  );
}
