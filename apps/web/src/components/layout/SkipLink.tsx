/**
 * Skip to the main content. A plain `href="#main"` would change the hash, and with HashRouter that is the
 * route "/main", which the catch-all sends to the Overview. So it moves focus and leaves the route alone.
 */
export function SkipLink() {
  return (
    <a
      href="#main"
      onClick={(event) => {
        event.preventDefault();
        document.getElementById("main")?.focus();
      }}
      className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-10 focus:rounded-md focus:bg-accent focus:px-3 focus:py-2 focus:text-accent-text"
    >
      Skip to content
    </a>
  );
}
