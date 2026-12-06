import { PanelRightOpen } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Outlet } from "react-router-dom";
import { readStored, writeStored } from "../../lib/storage";
import { useAuth } from "../../state/auth";
import { Button } from "../ui/button";
import { CommandPalette } from "./CommandPalette";
import { EventPanel } from "./EventPanel";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

type Theme = "dark" | "light";

function initialTheme(): Theme {
  return readStored("local", "theme") === "light" ? "light" : "dark";
}

export function Shell() {
  const { signOut } = useAuth();
  const [collapsed, setCollapsed] = useState(() => {
    const saved = readStored("local", "sidebar");
    if (saved !== null) return saved === "collapsed";
    // No saved choice: start icon-only on phones so the page keeps its width.
    return window.matchMedia?.("(max-width: 767px)").matches ?? false;
  });
  const [panelOpen, setPanelOpen] = useState(() => readStored("local", "panel") !== "closed");
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [paletteOpen, setPaletteOpen] = useState(false);

  useEffect(() => {
    document.documentElement.dataset["theme"] = theme;
  }, [theme]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const toggleSidebar = () => {
    setCollapsed((value) => {
      writeStored("local", "sidebar", value ? "expanded" : "collapsed");
      return !value;
    });
  };
  const setPanel = (open: boolean) => {
    writeStored("local", "panel", open ? "open" : "closed");
    setPanelOpen(open);
  };
  const toggleTheme = useCallback(() => {
    setTheme((value) => {
      const next = value === "dark" ? "light" : "dark";
      writeStored("local", "theme", next);
      return next;
    });
  }, []);
  const handleSignOut = useCallback(() => void signOut(), [signOut]);

  return (
    <div className="flex h-full flex-col">
      <TopBar
        collapsed={collapsed}
        onToggleSidebar={toggleSidebar}
        theme={theme}
        onToggleTheme={toggleTheme}
        onOpenPalette={() => setPaletteOpen(true)}
        onSignOut={handleSignOut}
      />
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="flex min-h-0 flex-1">
          <Sidebar collapsed={collapsed} />
          <main id="main" tabIndex={-1} className="min-w-0 flex-1 overflow-auto px-5 py-6 focus:outline-none md:px-8">
            <Outlet />
          </main>
        </div>
        {panelOpen ? (
          <EventPanel onClose={() => setPanel(false)} />
        ) : (
          <div className="flex justify-end border-t border-border p-2 lg:border-l lg:border-t-0">
            <Button variant="ghost" size="icon" onClick={() => setPanel(true)} aria-label="Open activity panel">
              <PanelRightOpen aria-hidden="true" className="h-4 w-4" />
            </Button>
          </div>
        )}
      </div>
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onToggleTheme={toggleTheme}
        onSignOut={handleSignOut}
      />
    </div>
  );
}
