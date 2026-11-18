import {
  Activity,
  Brain,
  CalendarClock,
  GitBranch,
  MessageSquarePlus,
  FolderGit2,
  LayoutDashboard,
  Plug,
  PenLine,
  Rss,
  Settings,
  ShieldCheck,
  Zap,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Planned but not built yet. Shown, clearly marked, and not navigable. */
  deferred?: boolean;
}

export const NAV: NavItem[] = [
  { label: "Overview", to: "/", icon: LayoutDashboard },
  { label: "Projects", to: "/projects", icon: FolderGit2, deferred: true },
  { label: "Command", to: "/command", icon: MessageSquarePlus },
  { label: "Workflows", to: "/workflows", icon: GitBranch },
  { label: "Skills", to: "/skills", icon: Zap },
  { label: "Runs", to: "/runs", icon: Activity },
  { label: "Approvals", to: "/approvals", icon: ShieldCheck },
  { label: "Calendar", to: "/calendar", icon: CalendarClock },
  { label: "Integrations", to: "/integrations", icon: Plug },
  { label: "Automations", to: "/automations", icon: CalendarClock, deferred: true },
  { label: "Memory", to: "/memory", icon: Brain, deferred: true },
  { label: "Research", to: "/research", icon: Rss, deferred: true },
  { label: "Content", to: "/content", icon: PenLine, deferred: true },
  { label: "Settings", to: "/settings", icon: Settings, deferred: true },
];
