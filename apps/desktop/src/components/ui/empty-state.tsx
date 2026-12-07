import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

/** A calm placeholder: an icon in a softly glowing disc above one line of guidance. */
export function EmptyState({ icon: Icon, children, action }: { icon: LucideIcon; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
      <span
        className="flex h-11 w-11 items-center justify-center rounded-full border border-line text-zinc-400"
        style={{ background: "radial-gradient(circle, color-mix(in srgb, var(--c-planner) 16%, transparent), transparent 70%)" }}
        aria-hidden
      >
        <Icon size={20} strokeWidth={1.5} />
      </span>
      <p className="max-w-xs text-xs leading-relaxed text-zinc-400">{children}</p>
      {action}
    </div>
  );
}
