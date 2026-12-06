/**
 * Theme tokens. The values live in src/index.css as CSS variables so themes can swap them.
 * `canvas`, `pane`, `raised`, `line` and the four stage names are the desktop's older names for the
 * shared tokens (bg, panel, panel-2, border, accent, accent-2, warn, ok); the shared names themselves
 * come from the `@theme` block in index.css, as in the web app.
 */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "var(--c-canvas)",
        pane: "var(--c-pane)",
        raised: "var(--c-raised)",
        line: "var(--c-line)",
        scanner: "var(--c-scanner)",
        planner: "var(--c-planner)",
        worker: "var(--c-worker)",
        auditor: "var(--c-auditor)",
        fault: "var(--c-fault)",
      },
    },
  },
};
