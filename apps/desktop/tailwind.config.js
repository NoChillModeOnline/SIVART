/** Industrial dark theme. Loaded by src/index.css via `@config`. */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#09090b",
        pane: "#18181b",
        line: "#27272a",
        scanner: "#06b6d4",
        planner: "#8b5cf6",
        worker: "#f59e0b",
        auditor: "#10b981",
        fault: "#ef4444",
      },
      fontFamily: {
        mono: ["ui-monospace", "SFMono-Regular", "Cascadia Mono", "Consolas", "monospace"],
      },
    },
  },
};
