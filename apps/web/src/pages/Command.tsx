import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { reasonText } from "../lib/reasons";
import type { WorkOrderDetail } from "../lib/types";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";
import { WorkOrderBadge } from "./Workflows";

export const MAX_SIGNAL = 2000;

export function Command() {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [plan, setPlan] = useState<WorkOrderDetail | null>(null);

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      setPlan(await api.submitSignal(text.trim()));
      setText("");
    } catch (caught: unknown) {
      setError(reasonText(caught instanceof ApiError ? caught.detail : "unreachable"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-3xl">Command</h1>
      <p className="text-sm text-muted">
        Try <span className="font-mono">add task: buy milk</span> or{" "}
        <span className="font-mono">add note: Buy milk | two litres</span>. Nothing runs until you approve it.
      </p>
      <form
        className="flex flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <label htmlFor="signal" className="text-sm font-medium">
          What should SIVART do?
        </label>
        <textarea
          id="signal"
          className="min-h-24 rounded-lg border border-border bg-panel-2/70 px-3 py-2 backdrop-blur"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <div className="flex items-center gap-3">
          <Button type="submit" variant="primary" disabled={busy || text.trim() === ""}>
            Submit
          </Button>
          <span className={text.length > MAX_SIGNAL ? "text-xs text-bad" : "text-xs text-muted"}>
            {text.length} / {MAX_SIGNAL}
          </span>
        </div>
      </form>
      {error && (
        <p role="alert" className="text-bad">
          {error}
        </p>
      )}
      {plan && (
        <Card aria-label="Plan preview">
          <CardTitle aside={<WorkOrderBadge status={plan.status} />}>Plan preview</CardTitle>
          <dl className="mb-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
            <dt className="text-muted">Type</dt>
            <dd>{plan.type ?? "none"}</dd>
            <dt className="text-muted">Title</dt>
            <dd>{plan.title ?? "none"}</dd>
            <dt className="text-muted">Steps</dt>
            <dd>{plan.steps.map((s) => s.tool).join(", ") || "none"}</dd>
          </dl>
          {plan.status === "blocked" && (
            <Notice tone="bad">Blocked: {reasonText(plan.reason) || "no reason given"}</Notice>
          )}
          {plan.status === "awaiting_approval" && (
            <Notice tone="warn">
              Nothing has run. Approve it on the{" "}
              <Link className="underline" to="/approvals">
                Approvals
              </Link>{" "}
              page, then open the work order and press Execute.
            </Notice>
          )}
          <p className="mt-3">
            <Link className="underline" to={`/workflows/${plan.id}`}>
              Open work order
            </Link>
          </p>
        </Card>
      )}
    </div>
  );
}
