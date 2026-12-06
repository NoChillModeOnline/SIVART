/** The SIVART wordmark, the same as the web app's: a breathing live dot and the name in the display face. */
export function Logo() {
  return (
    <div className="flex shrink-0 items-center gap-2 whitespace-nowrap" aria-label="SIVART OS">
      <span aria-hidden className="live-dot text-accent" />
      <span className="leading-none">
        <span className="block font-display text-base font-semibold tracking-[0.2em]">SIVART</span>
        <span className="mt-0.5 block font-mono text-xs uppercase tracking-[0.32em] text-muted">agent os</span>
      </span>
    </div>
  );
}
