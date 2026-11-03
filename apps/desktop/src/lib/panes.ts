/** Move keyboard focus to the next (or previous) pane marked `data-pane`, wrapping around. */
export function cyclePane(direction: 1 | -1, root: Document = document): HTMLElement | null {
  const panes = Array.from(root.querySelectorAll<HTMLElement>("[data-pane]"));
  if (panes.length === 0) return null;
  const current = panes.findIndex((p) => p.contains(root.activeElement));
  const next = panes[(current + direction + panes.length) % panes.length] ?? null;
  next?.focus();
  return next;
}

/** True when a keypress is going into a field, so single-key shortcuts such as "?" must stay out of it. */
export function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

export const SHORTCUTS: readonly { keys: string; does: string }[] = [
  { keys: "Ctrl/Cmd + K", does: "Open the command palette" },
  { keys: "Esc Esc", does: "Halt all runs (two presses within 0.4 s)" },
  { keys: "F6 / Shift + F6", does: "Move to the next / previous pane" },
  { keys: "?", does: "Show this list" },
  { keys: "Ctrl/Cmd + Shift + Space", does: "Bring the window to the front (system-wide)" },
];
