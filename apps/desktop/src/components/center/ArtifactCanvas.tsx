import { useState } from "react";
import { useArtifactStore } from "../../store/useArtifactStore";
import { LayoutDashboard, Play } from "lucide-react";
import { useUiStore } from "../../store/useUiStore";
import { Button } from "../ui/button";
import { EmptyState } from "../ui/empty-state";
import { isRecord } from "../../lib/guards";
import type { ChartSeries, ConfigOption, FormField, Widget } from "../../lib/types";

/** Structural check for agent-streamed JSON. Anything that fails is dropped, never rendered. */
export function parseWidget(value: unknown): Widget | null {
  if (!isRecord(value)) return null;
  const v = value;
  if (typeof v.title !== "string") return null;
  if (
    v.type === "chart" &&
    (v.variant === "line" || v.variant === "bar") &&
    isStrings(v.labels) &&
    Array.isArray(v.series) &&
    v.series.every(isSeries)
  ) {
    return { type: "chart", title: v.title, variant: v.variant, labels: v.labels, series: v.series };
  }
  if (v.type === "form" && Array.isArray(v.fields) && v.fields.every(isField)) {
    return { type: "form", title: v.title, fields: v.fields };
  }
  if (
    v.type === "table" &&
    isStrings(v.columns) &&
    Array.isArray(v.rows) &&
    v.rows.every(isStrings)
  ) {
    return { type: "table", title: v.title, columns: v.columns, rows: v.rows };
  }
  if (v.type === "config" && Array.isArray(v.options) && v.options.every(isOption)) {
    return { type: "config", title: v.title, options: v.options };
  }
  return null;
}

function isStrings(x: unknown): x is string[] {
  return Array.isArray(x) && x.every((s) => typeof s === "string");
}
function isSeries(x: unknown): x is ChartSeries {
  if (!isRecord(x)) return false;
  const s = x;
  return (
    typeof s.label === "string" &&
    Array.isArray(s.points) &&
    s.points.every((p) => typeof p === "number" && Number.isFinite(p))
  );
}
const SERIES_COLORS = ["var(--c-scanner)", "var(--c-planner)", "var(--c-worker)", "var(--c-auditor)"];

function Chart({ widget }: { widget: Extract<Widget, { type: "chart" }> }) {
  const W = 320;
  const H = 120;
  const max = Math.max(1, ...widget.series.flatMap((s) => s.points));
  const n = Math.max(1, widget.labels.length);
  const x = (i: number) => (n === 1 ? W / 2 : (i / (n - 1)) * (W - 8) + 4);
  const y = (v: number) => H - (v / max) * (H - 8) - 2;
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={widget.title}>
        {widget.series.map((s, si) => {
          const color = SERIES_COLORS[si % SERIES_COLORS.length];
          if (widget.variant === "line") {
            return (
              <polyline
                key={s.label}
                points={s.points.map((p, i) => `${x(i)},${y(p)}`).join(" ")}
                fill="none"
                stroke={color}
                strokeWidth={2}
              />
            );
          }
          const bw = W / n / (widget.series.length + 1);
          return s.points.map((p, i) => (
            <rect
              key={`${s.label}-${i}`}
              x={(i / n) * W + si * bw + 2}
              y={y(p)}
              width={bw}
              height={H - y(p)}
              fill={color}
              opacity={0.85}
            />
          ));
        })}
      </svg>
      <div className="mt-1 flex flex-wrap gap-3 text-xs text-zinc-400">
        {widget.series.map((s, si) => (
          <span key={s.label} className="flex items-center gap-1">
            <span className="h-2 w-2 rounded-sm" style={{ background: SERIES_COLORS[si % SERIES_COLORS.length] }} />
            {s.label}
          </span>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-xs text-zinc-400">
        {widget.labels.map((l) => (
          <span key={l}>{l}</span>
        ))}
      </div>
    </div>
  );
}

function isField(x: unknown): x is FormField {
  if (!isRecord(x)) return false;
  const f = x;
  return (
    typeof f.name === "string" &&
    typeof f.label === "string" &&
    (f.kind === "text" || f.kind === "number" || f.kind === "select") &&
    (f.options === undefined || isStrings(f.options))
  );
}
function isOption(x: unknown): x is ConfigOption {
  if (!isRecord(x)) return false;
  const o = x;
  return typeof o.key === "string" && typeof o.label === "string" && typeof o.value === "boolean";
}

/**
 * Renders widgets as plain React elements. All agent text goes through JSX (escaped); there is no
 * HTML injection and no iframe, so a widget can display and collect values but cannot run code.
 */
function WidgetView({ widget }: { widget: Widget }) {
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const body = (() => {
    switch (widget.type) {
      case "chart":
        return <Chart widget={widget} />;
      case "form":
        return (
          <form className="space-y-2" onSubmit={(e) => e.preventDefault()}>
            {widget.fields.map((f) => (
              <label key={f.name} className="block text-xs">
                <span className="text-zinc-400">{f.label}</span>
                {f.kind === "select" ? (
                  <select
                    className="mt-1 block w-full rounded border border-line bg-canvas p-1"
                    onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
                  >
                    {(f.options ?? []).map((o) => (
                      <option key={o}>{o}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    type={f.kind}
                    className="mt-1 block w-full rounded border border-line bg-canvas p-1"
                    onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
                  />
                )}
              </label>
            ))}
          </form>
        );
      case "table":
        return (
          <table className="w-full text-left text-xs">
            <thead>
              <tr>
                {widget.columns.map((c) => (
                  <th key={c} className="border-b border-line p-1 text-zinc-400">{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {widget.rows.map((r, i) => (
                <tr key={i}>
                  {r.map((cell, j) => (
                    <td key={j} className="border-b border-line/50 p-1">{cell}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        );
      case "config":
        return (
          <ul className="space-y-1 text-xs">
            {widget.options.map((o) => (
              <li key={o.key}>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    defaultChecked={o.value}
                    onChange={(e) => setValues({ ...values, [o.key]: e.target.checked })}
                  />
                  {o.label}
                </label>
              </li>
            ))}
          </ul>
        );
    }
  })();
  return (
    <section className="rounded-md border border-line bg-pane p-3">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-zinc-300">{widget.title}</h3>
      {body}
    </section>
  );
}

export function ArtifactCanvas({ payloads }: { payloads?: unknown[] }) {
  const stored = useArtifactStore((s) => s.payloads);
  const widgets = (payloads ?? stored).map(parseWidget).filter((w): w is Widget => w !== null);
  return (
    <div className="grid h-full auto-rows-min gap-3 overflow-auto p-3 md:grid-cols-2" data-testid="artifact-canvas">
      {widgets.length === 0 && (
        <div className="col-span-full min-h-[14rem]">
          <EmptyState
            icon={LayoutDashboard}
            action={
              <Button variant="primary" size="sm" onClick={() => useUiStore.getState().setRunDialogOpen(true)}>
                <Play size={12} /> Start a run
              </Button>
            }
          >
            No artifacts yet. Charts, tables and forms streamed by agents appear here.
          </EmptyState>
        </div>
      )}
      {widgets.map((w, i) => (
        <WidgetView key={i} widget={w} />
      ))}
    </div>
  );
}
