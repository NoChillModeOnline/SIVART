import { NavLink } from "react-router-dom";
import { cn } from "../../lib/utils";
import { NAV, type NavItem } from "./nav";

export function Sidebar({ collapsed }: { collapsed: boolean }) {
  const built = NAV.filter((item) => !item.deferred);
  const planned = NAV.filter((item) => item.deferred);
  return (
    <nav aria-label="Primary" className="border-r border-border/70 bg-bg/40 p-3 backdrop-blur">
      <ul className="flex flex-col gap-0.5">
        {built.map(({ label, to, icon: Icon }) => (
          <li key={to}>
            <NavLink
              to={to}
              end={to === "/"}
              title={label}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-3 rounded-lg px-3 py-2 transition-colors",
                  isActive
                    ? "bg-accent/12 font-semibold text-text shadow-[inset_2px_0_0_var(--accent),0_0_24px_-10px_var(--glow)]"
                    : "text-muted hover:bg-panel-2/60 hover:text-text",
                )
              }
            >
              <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
              <span className={cn(collapsed && "sr-only")}>{label}</span>
            </NavLink>
          </li>
        ))}
      </ul>
      <Planned items={planned} collapsed={collapsed} />
    </nav>
  );
}

/** Modules that are not built stay out of the way: one closed list, never a link. */
function Planned({ items, collapsed }: { items: NavItem[]; collapsed: boolean }) {
  return (
    <details className="mt-4 border-t border-border pt-3 text-muted">
      <summary
        className={cn("cursor-pointer list-none rounded-md px-3 py-1 text-sm hover:text-text", collapsed && "sr-only")}
      >
        Planned
      </summary>
      <ul className="mt-1 flex flex-col gap-0.5">
        {items.map(({ label, icon: Icon }) => (
          <li key={label}>
            <span
              aria-disabled="true"
              title={`${label}: planned, not built yet`}
              className="flex items-center gap-3 rounded-md px-3 py-1.5 opacity-60"
            >
              <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
              <span className={cn(collapsed && "sr-only")}>{label}</span>
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
}
