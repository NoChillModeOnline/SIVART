/** Theme tokens. The values live in src/index.css as CSS variables so themes can swap them. */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "var(--c-canvas)",
        pane: "var(--c-pane)",
        raised: "var(--c-raised)",
        accent: "var(--c-accent)",
        line: "var(--c-line)",
        scanner: "var(--c-scanner)",
        planner: "var(--c-planner)",
        worker: "var(--c-worker)",
        auditor: "var(--c-auditor)",
        fault: "var(--c-fault)",
      },
      fontFamily: {
        sans: ['"Inter Variable"', "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono Variable"', "ui-monospace", "Cascadia Mono", "Consolas", "monospace"],
      },
    },
  },
};
