import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The desktop and the web app share one look, but each keeps its own copy of the colour tokens and
 * fonts (they are separate npm projects). This test fails when the copies differ, so a colour changed
 * in one place cannot silently leave the other behind.
 *
 * Not compared, on purpose: the web-only calendar colours (--cal-*), and everything the desktop adds
 * (--fx, the contrast theme, the older --c-* names). Text size differs by design (desktop 13px, web 15px).
 */
const here = dirname(fileURLToPath(import.meta.url));
const read = (rel: string): string => readFileSync(resolve(here, rel), "utf8");
const WEB = read("../../../web/src/index.css");
const DESKTOP = read("../index.css");

/** The text between the braces of the first rule whose selector line starts with `selector`. */
function block(css: string, selector: RegExp): string {
  const m = selector.exec(css);
  if (m === null) throw new Error(`no rule matches ${String(selector)}`);
  const open = css.indexOf("{", m.index);
  let depth = 0;
  for (let i = open; i < css.length; i++) {
    if (css[i] === "{") depth++;
    if (css[i] === "}" && --depth === 0) return css.slice(open + 1, i);
  }
  throw new Error(`unclosed rule for ${String(selector)}`);
}

/** `--name: value;` declarations, with whitespace collapsed so formatting never matters. */
function declarations(body: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const m of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    out.set(m[1] as string, (m[2] as string).replace(/\s+/g, " ").trim());
  }
  return out;
}

const SHARED = (name: string): boolean => !name.startsWith("--cal-");

function expectSameTokens(web: Map<string, string>, desktop: Map<string, string>): void {
  const shared = [...web.keys()].filter(SHARED);
  expect(shared.length).toBeGreaterThan(20); // guards against a parser that silently finds nothing
  const missing = shared.filter((k) => !desktop.has(k));
  expect(missing, "tokens the web app has and the desktop lacks").toEqual([]);
  const differing = shared.filter((k) => desktop.get(k) !== web.get(k)).map((k) => `${k}: web ${web.get(k)} / desktop ${desktop.get(k)}`);
  expect(differing, "tokens whose values differ").toEqual([]);
}

describe("desktop and web themes stay identical", () => {
  it("dark colour tokens", () => {
    expectSameTokens(
      declarations(block(WEB, /^:root\s*\{/m)),
      declarations(block(DESKTOP, /^:root,\s*\n:root\[data-theme="dark"\]\s*\{/m)),
    );
  });

  it("light colour tokens", () => {
    expectSameTokens(
      declarations(block(WEB, /^\[data-theme="light"\]\s*\{/m)),
      declarations(block(DESKTOP, /^:root\[data-theme="light"\]\s*\{/m)),
    );
  });

  it("tailwind theme: colour names and font stacks", () => {
    const web = declarations(block(WEB, /^@theme inline\s*\{/m));
    const desktop = declarations(block(DESKTOP, /^@theme inline\s*\{/m));
    expect([...web.keys()].length).toBeGreaterThan(10);
    expect(Object.fromEntries(desktop)).toEqual(Object.fromEntries(web));
  });

  it("the parser would notice a changed value", () => {
    const a = declarations(":root { --accent: #55d6ff; }");
    const b = declarations(":root { --accent: #55d6fe; }");
    expect(() => expectSameTokens(new Map([...a, ...Array.from({ length: 25 }, (_, i) => [`--t${i}`, "x"] as const)]), new Map([...b, ...Array.from({ length: 25 }, (_, i) => [`--t${i}`, "x"] as const)]))).toThrow();
  });
});
