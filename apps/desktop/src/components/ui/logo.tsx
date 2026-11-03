/** The SIVART mark: a ring split into the four stage colours around a bright core, plus the wordmark. */
export function Logo({ size = 26 }: { size?: number }) {
  return (
    <div className="flex items-center gap-2.5" aria-label="SIVART OS">
      <span className="brand-spin relative inline-block shrink-0" style={{ width: size, height: size }} aria-hidden>
        <span className="brand-turn absolute inset-0">
          <span className="brand-ring absolute inset-0 rounded-full" />
          <span className="absolute inset-[34%] rounded-full bg-[var(--c-text)] opacity-90" />
        </span>
      </span>
      <span className="leading-none">
        <span className="block text-[15px] font-semibold tracking-[0.2em]">SIVART</span>
        <span className="mt-0.5 block font-mono text-[9px] uppercase tracking-[0.32em] text-zinc-400">agent os</span>
      </span>
    </div>
  );
}
