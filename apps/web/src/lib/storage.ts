// Per-viewer conveniences only (layout, theme, unsent drafts). Storage can be blocked or throw,
// and the app must work without it. Never store the owner token or anything sensitive here.

type Kind = "local" | "session";

function area(kind: Kind): Storage | null {
  try {
    return kind === "local" ? window.localStorage : window.sessionStorage;
  } catch {
    return null;
  }
}

export function readStored(kind: Kind, key: string): string | null {
  try {
    return area(kind)?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

export function writeStored(kind: Kind, key: string, value: string): void {
  try {
    area(kind)?.setItem(key, value);
  } catch {
    // quota or privacy mode: carry on without persistence
  }
}
