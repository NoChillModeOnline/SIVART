import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

/**
 * Radix dialogs have no z-index of their own, so any pane element with a z-index (the diff pane's
 * empty-state overlay, Monaco widgets) paints over them. Every dialog must set one explicitly.
 */
function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? sources(join(dir, e.name)) : /\.tsx$/.test(e.name) && !/test/.test(e.name) ? [join(dir, e.name)] : [],
  );
}

describe("dialog stacking", () => {
  const files = sources(join(__dirname, ".."));
  const tags = files.flatMap((f) => {
    const text = readFileSync(f, "utf8");
    return [...text.matchAll(/<Dialog\.(Overlay|Content)[^>]*className="([^"]*)"/g)].map((m) => ({
      file: f,
      kind: m[1],
      classes: m[2] ?? "",
    }));
  });

  it("finds the dialogs", () => {
    expect(tags.filter((t) => t.kind === "Content").length).toBeGreaterThanOrEqual(5);
  });

  it.each(tags.map((t) => [t.file.split(/[\\/]/).slice(-2).join("/"), t.kind, t.classes] as const))(
    "%s %s has a z-index above every pane",
    (_file, kind, classes) => {
      const want = kind === "Overlay" ? "z-[1000]" : "z-[1001]";
      expect(classes).toContain(want);
      // every dialog gets the 3D pop-in, and its backdrop is blurred
      expect(classes).toContain(kind === "Overlay" ? "backdrop-blur" : "pop-in");
    },
  );

  it("toasts sit above dialogs", () => {
    const toaster = readFileSync(join(__dirname, "..", "components", "ui", "toaster.tsx"), "utf8");
    expect(toaster).toContain("z-[1100]");
  });
});
