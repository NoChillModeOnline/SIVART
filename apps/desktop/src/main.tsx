import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { startDemo } from "./lib/demo";
import { bindEvents, ipc, isTauri } from "./lib/ipc";
import { autoConnect } from "./lib/session";
import { useTrayStatus } from "./lib/useTrayStatus";
import { useAgentStore } from "./store/useAgentStore";
import { useProjectStore } from "./store/useProjectStore";
import { applyTheme, useThemeStore } from "./store/useThemeStore";
import { Shell } from "./layouts/Shell";

function App() {
  useTrayStatus();
  useEffect(() => {
    void autoConnect(); // sign in from .env if it has a token, else show the Connect dialog
  }, []);
  useEffect(() => {
    // Start on a folder the app is actually allowed to read, not a made-up one.
    void ipc.approvedRoots().then((roots) => {
      useProjectStore.getState().setDesktopRoots(roots);
      const first = roots[0];
      if (first !== undefined && useAgentStore.getState().projectPath === "") {
        useAgentStore.getState().setProjectPath(first);
      }
    }).catch(() => undefined);
  }, []);

  useEffect(() => {
    let off: (() => void) | undefined;
    let cancelled = false;
    if (isTauri()) {
      void bindEvents().then((un) => {
        if (cancelled) un();
        else off = un;
      });
    } else {
      off = startDemo(); // plain browser / vite dev: simulated feed
    }
    return () => {
      cancelled = true;
      off?.();
    };
  }, []);
  return <Shell />;
}

applyTheme(useThemeStore.getState().theme); // before first paint, so there is no flash of the wrong theme

const root = document.getElementById("root");
if (root === null) throw new Error("missing #root");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
