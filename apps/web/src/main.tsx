import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";
import { readStored } from "./lib/storage";

// Apply the saved theme before the first paint so there is no flash of the wrong one.
document.documentElement.dataset["theme"] = readStored("local", "theme") === "light" ? "light" : "dark";

const root = document.getElementById("root");
if (root === null) throw new Error("missing #root");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
