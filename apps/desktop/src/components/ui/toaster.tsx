import { X } from "lucide-react";
import { useEffect } from "react";
import { cn } from "../../lib/utils";
import { useToastStore, type Toast } from "../../store/useToastStore";

const TONE: Record<Toast["tone"], string> = {
  ok: "border-auditor/60",
  fail: "border-fault/70",
  info: "border-line",
};
const LIFETIME_MS = 8000;

function ToastItem({ toast }: { toast: Toast }) {
  const dismiss = useToastStore((s) => s.dismiss);
  useEffect(() => {
    // Failures stay until dismissed; everything else clears itself.
    if (toast.tone === "fail") return;
    const t = setTimeout(() => dismiss(toast.id), LIFETIME_MS);
    return () => clearTimeout(t);
  }, [toast.id, toast.tone, dismiss]);

  return (
    <div
      role={toast.tone === "fail" ? "alert" : "status"}
      className={cn("toast-in flex items-start gap-3 rounded-md border bg-pane px-3 py-2 text-xs shadow-xl", TONE[toast.tone])}
    >
      <span className="min-w-0 flex-1 break-words">{toast.text}</span>
      {toast.onAction !== undefined && (
        <button
          className="shrink-0 font-semibold text-scanner hover:underline"
          onClick={() => {
            toast.onAction?.();
            dismiss(toast.id);
          }}
        >
          {toast.actionLabel ?? "Open"}
        </button>
      )}
      <button aria-label="Dismiss" className="shrink-0 text-zinc-400 hover:text-zinc-100" onClick={() => dismiss(toast.id)}>
        <X size={13} />
      </button>
    </div>
  );
}

export function Toaster() {
  const toasts = useToastStore((s) => s.toasts);
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-[1100] flex w-96 max-w-[92vw] flex-col gap-2 [&>*]:pointer-events-auto">
      {toasts.map((t) => (
        <ToastItem key={t.id} toast={t} />
      ))}
    </div>
  );
}
