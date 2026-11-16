import * as Dialog from "@radix-ui/react-dialog";
import { useState, type FormEvent } from "react";
import { ipc, isTauri } from "../lib/ipc";
import { refreshProject } from "../lib/project";
import { signInFromEnv } from "../lib/session";
import { apiSourceLabel, connectMessage, useConnectionStore } from "../store/useConnectionStore";
import { Button } from "./ui/button";

/**
 * Asks for the owner token and hands it straight to the backend. The token lives only in this
 * input's state, is cleared on every attempt, and is never stored or logged. The backend keeps just
 * the session cookie, in memory.
 */
export function ConnectDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [token, setToken] = useState("");
  const status = useConnectionStore((s) => s.status);
  const error = useConnectionStore((s) => s.error);
  const setStatus = useConnectionStore((s) => s.setStatus);
  const native = isTauri();
  const envHasToken = useConnectionStore((s) => s.envHasToken);
  const envPath = useConnectionStore((s) => s.envPath);
  const apiBase = useConnectionStore((s) => s.apiBase);
  const apiSource = useConnectionStore((s) => s.apiSource);

  const useEnv = async () => {
    if (status === "connecting") return;
    const failure = await signInFromEnv();
    if (failure === null) onOpenChange(false);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const value = token.trim();
    if (value === "" || status === "connecting") return;
    setToken("");
    setStatus("connecting");
    try {
      await ipc.connect(value);
      setStatus("connected");
      void refreshProject(); // learn the API's allowed folders and move to one
      onOpenChange(false);
    } catch (err) {
      setStatus("disconnected", typeof err === "string" ? err : "unknown");
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/70" />
        <Dialog.Content className="pop-in fixed z-[1001] top-1/2 left-1/2 w-96 max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-line bg-pane p-4 shadow-2xl">
          <Dialog.Title className="text-sm font-semibold">Connect to SIVART</Dialog.Title>
          <Dialog.Description className="mt-1 text-xs text-zinc-400">
            {envHasToken
              ? "Use the token from .env, or paste one. A pasted token is sent once and not stored."
              : "Paste the owner token. It is sent once and not stored."}
          </Dialog.Description>
          {!native && (
            <p className="mt-2 text-xs text-worker" role="note">
              Running in a browser: this is the demo feed. Connecting works in the desktop app only.
            </p>
          )}
          {apiBase !== null ? (
            <p className="mt-2 text-xs text-zinc-400">
              Connecting to <span className="font-mono text-zinc-200">{apiBase}</span> ({apiSourceLabel(apiSource)})
            </p>
          ) : (
            apiSource !== "default" && (
              <p className="mt-2 text-xs text-fault">
                {apiSourceLabel(apiSource)} is not a plain http address on this machine, so it is not used.
              </p>
            )
          )}
          {envHasToken && (
            <div className="mt-3 space-y-1">
              <Button variant="primary" className="w-full" onClick={() => void useEnv()} disabled={status === "connecting"}>
                Use token from .env
              </Button>
              <p className="truncate font-mono text-[11px] text-zinc-400" title={envPath ?? undefined}>
                {envPath}
              </p>
            </div>
          )}
          <form onSubmit={(e) => void submit(e)} className="mt-3 space-y-3">
            <input
              type="password"
              autoComplete="off"
              autoFocus
              value={token}
              onChange={(e) => setToken(e.target.value)}
              aria-label="Owner token"
              disabled={!native}
              className="w-full rounded border border-line bg-canvas p-2 font-mono text-sm outline-none focus:border-scanner"
            />
            {error !== null && (
              <p role="alert" className="text-xs text-fault">
                {connectMessage(error, { base: apiBase, source: apiSource })}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" disabled={!native || token.trim() === "" || status === "connecting"}>
                {status === "connecting" ? "Connecting..." : "Connect"}
              </Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
