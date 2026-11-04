import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Colours must come from the CSS tokens in index.css so every theme reaches the DAG, gauge and charts.
const FILES = [
  "src/components/pipeline/nodes.tsx",
  "src/components/pipeline/PipelineCanvas.tsx",
  "src/components/left/LeftPane.tsx",
  "src/components/center/ArtifactCanvas.tsx",
];

describe("colour tokens", () => {
  it.each(FILES)("%s has no hex or rgb literals", (file) => {
    const src = readFileSync(file, "utf8");
    // `rgb(255 255 255 / x)` white/black highlights are depth effects, not theme colours.
    const stripped = src.replace(/rgb\((?:255 255 255|0 0 0) \/ [\d.]+\)/g, "");
    expect(stripped).not.toMatch(/#[0-9a-fA-F]{6}\b|rgba\(/);
  });
});
