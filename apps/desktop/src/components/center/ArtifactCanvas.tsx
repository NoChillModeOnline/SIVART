import { useState } from "react";
import type { ConfigOption, FormField, Widget } from "../../lib/types";

/** Structural check for agent-streamed JSON. Anything that fails is dropped, never rendered. */
export function parseWidget(value: unknown): Widget | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  if (typeof v.title !== "string") return null;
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
function isField(x: unknown): x is FormField {
  if (typeof x !== "object" || x === null) return false;
  const f = x as Record<string, unknown>;
  return (
    typeof f.name === "string" &&
    typeof f.label === "string" &&
    (f.kind === "text" || f.kind === "number" || f.kind === "select") &&
    (f.options === undefined || isStrings(f.options))
  );
}
function isOption(x: unknown): x is ConfigOption {
  if (typeof x !== "object" || x === null) return false;
  const o = x as Record<string, unknown>;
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

const SAMPLE: unknown[] = [
  { type: "table", title: "Provider comparison", columns: ["Provider", "Cost", "Local"], rows: [["Ollama", "$0", "yes"], ["Hosted", "$$", "no"]] },
  { type: "config", title: "Run options", options: [{ key: "dry", label: "Dry run", value: true }] },
  { type: "form", title: "New task", fields: [{ name: "path", label: "Project path", kind: "text" }] },
];

export function ArtifactCanvas({ payloads = SAMPLE }: { payloads?: unknown[] }) {
  const widgets = payloads.map(parseWidget).filter((w): w is Widget => w !== null);
  return (
    <div className="grid h-full auto-rows-min gap-3 overflow-auto p-3 md:grid-cols-2" data-testid="artifact-canvas">
      {widgets.length === 0 && <p className="text-zinc-500">No artifacts yet.</p>}
      {widgets.map((w, i) => (
        <WidgetView key={i} widget={w} />
      ))}
    </div>
  );
}
