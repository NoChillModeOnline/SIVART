import { DiffEditor } from "@monaco-editor/react";
import { Check, GitCompareArrows, X } from "lucide-react";
import { EmptyState } from "../ui/empty-state";
import { useState } from "react";
import "../../lib/monaco";
import { ipc } from "../../lib/ipc";
import { useApprovalStore } from "../../store/useApprovalStore";
import { monacoTheme, useThemeStore } from "../../store/useThemeStore";
import { Button } from "../ui/button";

/**
 * Review surface for the oldest pending approval. An approval is a tool call, not a file patch:
 * the left side is "nothing" and the right side is the exact (redacted) arguments that will run.
 * Approve and Reject send the owner's decision to the API; the gate decides and executes, not us.
 */
export function DiffView() {
  const request = useApprovalStore((s) => s.queue[0]);
  const resolve = useApprovalStore((s) => s.resolve);
  const [failed, setFailed] = useState(false);
  const theme = useThemeStore((s) => s.theme);

  const decide = async (approve: boolean) => {
    if (request === undefined) return;
    try {
      await ipc.decideApproval(request.id, approve);
    } catch {
      setFailed(true); // keep it on screen: a failed send must not look like a decision
      return;
    }
    setFailed(false);
    resolve(request.id);
  };

  return (
    <div className="relative flex h-full flex-col">
      {request === undefined && (
        // The editor below stays mounted: unmounting it disposes its models first and Monaco throws
        // "TextModel got disposed before DiffEditorWidget model got reset".
        <div className="absolute inset-0 z-10 bg-pane">
          <EmptyState icon={GitCompareArrows}>
            No pending approvals. Requests that need your decision appear here as a diff.
          </EmptyState>
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-1.5">
        <span className="font-mono text-xs text-zinc-300">
          {request === undefined ? "–" : request.title}{" "}
          {request !== undefined && <span className="text-fault">[{request.risk}]</span>}
        </span>
        <div className="flex items-center gap-2">
          {failed && (
            <span role="alert" className="text-xs text-fault">
              Decision could not be sent. Still pending.
            </span>
          )}
          <Button variant="primary" size="sm" disabled={request === undefined} onClick={() => void decide(true)}>
            <Check size={14} /> Approve Diff
          </Button>
          <Button variant="danger" size="sm" disabled={request === undefined} onClick={() => void decide(false)}>
            <X size={14} /> Reject
          </Button>
        </div>
      </div>
      {request?.hidden !== undefined && request.hidden.length > 0 && (
        <p className="border-b border-line px-3 py-1 text-[11px] text-worker" role="note">
          Not shown in full: {request.hidden.join(", ")}. Approving covers the real values.
        </p>
      )}
      <div className="min-h-0 flex-1">
        <DiffEditor
          original=""
          modified={request?.body ?? ""}
          language="json"
          theme={monacoTheme(theme)}
          options={{ readOnly: true, renderSideBySide: true, minimap: { enabled: false }, automaticLayout: true, experimentalGpuAcceleration: "on" }}
        />
      </div>
    </div>
  );
}
