/** Sample widgets for the demo feed only. */
export const DEMO_ARTIFACTS: unknown[] = [
  { type: "chart", title: "Runs per month", variant: "line", labels: ["Jan", "Feb", "Mar", "Apr", "May"], series: [{ label: "Succeeded", points: [3, 7, 5, 9, 12] }, { label: "Failed", points: [1, 0, 2, 1, 1] }] },
  { type: "chart", title: "Tokens by skill", variant: "bar", labels: ["status", "notes", "scan"], series: [{ label: "Input", points: [40, 22, 65] }, { label: "Output", points: [12, 9, 30] }] },
  { type: "table", title: "Provider comparison", columns: ["Provider", "Cost", "Local"], rows: [["Ollama", "$0", "yes"], ["Hosted", "$$", "no"]] },
  { type: "config", title: "Run options", options: [{ key: "dry", label: "Dry run", value: true }] },
  { type: "form", title: "New task", fields: [{ name: "path", label: "Project path", kind: "text" }] },
];
