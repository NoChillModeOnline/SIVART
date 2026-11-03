import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { startDemo } from "./lib/demo";
import { bindEvents, isTauri } from "./lib/ipc";
import { Shell } from "./layouts/Shell";

function App() {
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

const root = document.getElementById("root");
if (root === null) throw new Error("missing #root");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
