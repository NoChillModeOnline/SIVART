import { DiffEditor } from "@monaco-editor/react";
import { Check, X } from "lucide-react";
import { useState } from "react";
import "../../lib/monaco";
import { ipc } from "../../lib/ipc";
import { Button } from "../ui/button";

export interface DiffProposal {
  path: string;
  original: string;
  modified: string;
  /** Unified patch text; only ever sent to the backend as a proposal. */
  patch: string;
}

const SAMPLE: DiffProposal = {
  path: "packages/example.py",
  original: "def greet() -> str:\n    return 'hi'\n",
  modified: "def greet(name: str) -> str:\n    return f'hi {name}'\n",
  patch: "--- a/packages/example.py\n+++ b/packages/example.py\n",
};

export function DiffView({ proposal = SAMPLE }: { proposal?: DiffProposal }) {
  const [note, setNote] = useState<string | null>(null);

  const approve = async () => {
    // The backend refuses direct patching; this surfaces that honestly instead of pretending.
    const applied = await ipc.applyFilePatch(proposal.patch).catch(() => false);
    setNote(applied ? "Patch applied." : "Not applied: patches go through an approved run.");
  };

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-line px-3 py-1.5">
        <span className="font-mono text-xs text-zinc-400">{proposal.path}</span>
        <div className="flex items-center gap-2">
          {note !== null && <span className="text-xs text-zinc-400" role="status">{note}</span>}
          <Button variant="primary" size="sm" onClick={() => void approve()}>
            <Check size={14} /> Approve Diff
          </Button>
          <Button variant="danger" size="sm" onClick={() => setNote("Rejected.")}>
            <X size={14} /> Reject
          </Button>
        </div>
      </div>
      <div className="min-h-0 flex-1">
        <DiffEditor
          original={proposal.original}
          modified={proposal.modified}
          theme="vs-dark"
          options={{ readOnly: true, renderSideBySide: true, minimap: { enabled: false }, automaticLayout: true }}
        />
      </div>
    </div>
  );
}
