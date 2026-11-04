import * as Dialog from "@radix-ui/react-dialog";
import * as Switch from "@radix-ui/react-switch";
import { ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { formatCountdown, summarize, useCountdown } from "../../lib/approvals";
import { ipc } from "../../lib/ipc";
import type { RiskGrade } from "../../lib/types";
import { cn } from "../../lib/utils";
import { canBypass, useApprovalStore } from "../../store/useApprovalStore";
import { Button } from "../ui/button";

const RISK_STYLE: Record<RiskGrade, string> = {
  low: "text-auditor border-auditor/60",
  medium: "text-worker border-worker/60",
  critical: "text-fault border-fault/70",
};

/** Shows the oldest pending approval. Body text is rendered as plain text inside <pre>. */
export function ApprovalModal() {
  const request = useApprovalStore((s) => s.queue[0]);
  const resolve = useApprovalStore((s) => s.resolve);
  const trust = useApprovalStore((s) => s.trust);
  const [bypass, setBypass] = useState(false);
  const [failed, setFailed] = useState(false);
  const modalOpen = useApprovalStore((s) => s.modalOpen);
  const setModalOpen = useApprovalStore((s) => s.setModalOpen);
  const pending = useApprovalStore((s) => s.queue.length);
  const [busy, setBusy] = useState(false);
  const left = useCountdown(request?.expiresAt);
  const requestId = request?.id;

  // A failure belongs to the request it happened on; the next one starts clean.
  useEffect(() => setFailed(false), [requestId]);

  if (request === undefined || !modalOpen) return null;
  const bypassAllowed = canBypass(request);
  const expired = left !== null && left <= 0;
  const summary = summarize(request);

  const decide = async (approve: boolean) => {
    if (busy) return;
    setBusy(true);
    try {
      await ipc.decideApproval(request.id, approve);
    } catch {
      setFailed(true);
      return; // keep the request on screen; a failed decision must not look like a decision
    } finally {
      setBusy(false);
    }
    if (approve && bypass && bypassAllowed) trust(request.kind);
    setBypass(false);
    setFailed(false);
    resolve(request.id);
  };

  return (
    <Dialog.Root open>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/70" />
        <Dialog.Content
          className="pop-in fixed z-[1001] top-1/2 left-1/2 w-[34rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-line bg-pane p-4 shadow-2xl"
          onEscapeKeyDown={(e) => e.preventDefault()}
          onInteractOutside={(e) => e.preventDefault()}
        >
          <Dialog.Title className="flex items-center gap-2 text-sm font-semibold">
            <ShieldAlert size={16} className="text-fault" />
            Approval required: {request.title}
          </Dialog.Title>
          <Dialog.Description className="mt-1 text-xs text-zinc-400">
            Nothing runs until you decide. Kind: {request.kind}.
            {pending > 1 && ` ${pending - 1} more waiting.`}
          </Dialog.Description>

          <p className="mt-3 text-sm" data-testid="approval-summary">
            {summary.headline}
          </p>
          {summary.fields.length > 0 && (
            <p className="mt-1 text-xs text-zinc-400">With: {summary.fields.join(", ")}</p>
          )}
          {left !== null && (
            <p className={cn("mt-1 text-xs", left < 60 ? "text-fault" : "text-zinc-400")} data-testid="approval-expiry">
              {expired ? "Expired: the API will refuse a decision." : `Expires in ${formatCountdown(left)}`}
            </p>
          )}

          <div className="mt-3 flex items-center gap-2 text-xs">
            Risk
            <span
              className={cn("rounded border px-2 py-0.5 font-semibold uppercase", RISK_STYLE[request.risk])}
              data-testid="risk-grade"
            >
              {request.risk}
            </span>
          </div>

          {request.hidden !== undefined && request.hidden.length > 0 && (
            <p className="mt-2 text-xs text-worker" role="note">
              Not shown in full: {request.hidden.join(", ")}. Approving covers the real values.
            </p>
          )}

          <pre
            className="mt-3 max-h-56 overflow-auto rounded border border-line bg-canvas p-2 font-mono text-xs whitespace-pre-wrap"
            data-testid="approval-body"
          >
            {request.body}
          </pre>

          <label className="mt-3 flex items-center gap-2 text-xs">
            <Switch.Root
              checked={bypass && bypassAllowed}
              disabled={!bypassAllowed}
              onCheckedChange={setBypass}
              aria-label="Skip prompts for this kind this session"
              className="h-4 w-8 rounded-full bg-line data-[state=checked]:bg-auditor disabled:opacity-40"
            >
              <Switch.Thumb className="block h-3 w-3 translate-x-0.5 rounded-full bg-white transition-transform data-[state=checked]:translate-x-4" />
            </Switch.Root>
            Skip prompts for low-risk {request.kind} this session
            {!bypassAllowed && <span className="text-zinc-400">(not available for {request.risk} risk)</span>}
          </label>

          {failed && (
            <p role="alert" className="mt-2 text-xs text-fault">
              Decision could not be sent. The request is still pending.
            </p>
          )}

          <div className="mt-4 flex justify-end gap-2">
            <Button variant="ghost" className="mr-auto" onClick={() => setModalOpen(false)}>
              Decide later
            </Button>
            <Button variant="danger" disabled={busy} onClick={() => void decide(false)}>
              Deny
            </Button>
            <Button variant="primary" disabled={expired || busy} onClick={() => void decide(true)}>
              Approve
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
