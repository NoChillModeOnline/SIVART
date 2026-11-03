import type { CSSProperties, ReactNode } from "react";
import { cn } from "../../lib/utils";

export type Accent = "scanner" | "planner" | "worker" | "auditor" | "fault";

/**
 * Rounded card with a title bar: the unit every pane in the shell is built from. `accent` picks the
 * stage colour of the title wash and marker dot; `order` staggers the entrance.
 */
export function Frame({
  title,
  actions,
  children,
  className,
  bodyClassName,
  accent = "scanner",
  order = 0,
}: {
  title: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
  accent?: Accent;
  order?: number;
}) {
  const style = { "--accent": `var(--c-${accent})`, "--i": order } as CSSProperties;
  return (
    <section
      aria-label={title}
      data-pane={title}
      tabIndex={-1} // focusable by script only, so F6 can land here without adding a tab stop
      style={style}
      className={cn("surface rise flex h-full min-h-0 flex-col overflow-hidden rounded-lg", className)}
    >
      <header className="pane-head flex h-9 shrink-0 items-center justify-between border-b border-line px-3">
        <h2 className="flex items-center gap-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.14em] text-zinc-300">
          <span className="pane-dot" aria-hidden />
          {title}
        </h2>
        {actions}
      </header>
      <div className={cn("min-h-0 flex-1", bodyClassName)}>{children}</div>
    </section>
  );
}
