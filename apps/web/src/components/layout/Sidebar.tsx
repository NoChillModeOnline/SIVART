import { NavLink } from "react-router-dom";
import { Badge } from "../ui/badge";
import { cn } from "../../lib/utils";
import { NAV } from "./nav";

export function Sidebar({ collapsed }: { collapsed: boolean }) {
  return (
    <nav aria-label="Primary" className="border-r border-border bg-panel p-2">
      <ul className="flex flex-col gap-1">
        {NAV.map(({ label, to, icon: Icon, deferred }) => (
          <li key={to}>
            {deferred ? (
              <span
                aria-disabled="true"
                title={`${label}: planned, not built yet`}
                className="flex items-center gap-3 rounded-md px-3 py-2 text-muted opacity-70"
              >
                <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
                <span className={cn(collapsed && "sr-only")}>{label}</span>
                <Badge className={cn("ml-auto", collapsed && "sr-only")}>Deferred</Badge>
              </span>
            ) : (
              <NavLink
                to={to}
                end={to === "/"}
                title={label}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-3 rounded-md px-3 py-2 hover:bg-panel-2",
                    isActive ? "bg-panel-2 font-medium text-text" : "text-muted",
                  )
                }
              >
                <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
                <span className={cn(collapsed && "sr-only")}>{label}</span>
              </NavLink>
            )}
          </li>
        ))}
      </ul>
    </nav>
  );
}
