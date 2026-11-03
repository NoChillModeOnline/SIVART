import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/** Rounded card with a title bar: the unit every pane in the shell is built from. */
export function Frame({
  title,
  actions,
  children,
  className,
  bodyClassName,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section
      aria-label={title}
      data-pane={title}
      tabIndex={-1} // focusable by script only, so F6 can land here without adding a tab stop
      className={cn("flex h-full min-h-0 flex-col overflow-hidden rounded-lg border border-line bg-pane", className)}
    >
      <header className="flex h-9 shrink-0 items-center justify-between border-b border-line px-3">
        <h2 className="text-[11px] font-semibold uppercase tracking-wider text-zinc-300">{title}</h2>
        {actions}
      </header>
      <div className={cn("min-h-0 flex-1", bodyClassName)}>{children}</div>
    </section>
  );
}
