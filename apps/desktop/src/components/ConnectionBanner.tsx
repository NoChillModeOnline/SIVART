import { connectMessage, useConnectionStore } from "../store/useConnectionStore";

/**
 * Says plainly, above everything, that nothing on screen is live. The connect dialog used to be the
 * only place this showed, and it covers the rest of the window. Not shown while connected or while
 * the first attempt is still running.
 */
export function ConnectionBanner() {
  const status = useConnectionStore((s) => s.status);
  const error = useConnectionStore((s) => s.error);
  const apiBase = useConnectionStore((s) => s.apiBase);
  const apiSource = useConnectionStore((s) => s.apiSource);
  const setDialogOpen = useConnectionStore((s) => s.setDialogOpen);
  if (status === "connected" || status === "connecting") return null;

  const reconnecting = status === "reconnecting";
  const detail = connectMessage(error ?? "unreachable", { base: apiBase, source: apiSource });
  return (
    <div
      role="alert"
      data-testid="connection-banner"
      className="flex flex-wrap items-center gap-3 rounded-lg border border-fault/70 bg-pane px-4 py-2 text-sm"
    >
      <span className="rounded-full border border-fault px-2 py-0.5 text-xs font-medium text-fault">
        {reconnecting ? "Reconnecting" : "Not connected"}
      </span>
      <p className="min-w-0 flex-1 text-zinc-200">
        {detail} Nothing below is live.{" "}
        {reconnecting ? "The app keeps retrying by itself." : "Start the API, then connect."}
      </p>
      {!reconnecting && (
        <button
          type="button"
          onClick={() => setDialogOpen(true)}
          className="h-8 rounded-md border border-line bg-canvas px-3 text-xs font-medium text-zinc-100 hover:border-zinc-500"
        >
          Connect
        </button>
      )}
    </div>
  );
}
