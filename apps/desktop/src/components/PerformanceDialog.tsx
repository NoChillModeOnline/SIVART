import * as Dialog from "@radix-ui/react-dialog";
import { EFFECTS, GPU_PREFS, usePerfStore, type Effects, type GpuPreference } from "../lib/perf";
import { cn } from "../lib/utils";

const EFFECT_HELP: Record<Effects, string> = {
  full: "Starfield, pointer depth and every flourish.",
  balanced: "Status lights and pipeline motion only. 3D view capped at 30 fps and standard sharpness.",
  off: "Flat and still. Lowest CPU and GPU use.",
};
const GPU_HELP: Record<GpuPreference, string> = {
  high: "Use the fast graphics chip for the 3D view.",
  default: "Let Windows choose.",
  low: "Use the integrated chip and the plain terminal renderer. Saves battery and memory. Reopen the terminal to apply.",
};
const label = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function Choice<T extends string>({
  name,
  value,
  options,
  help,
  onChange,
}: {
  name: string;
  value: T;
  options: readonly T[];
  help: Record<T, string>;
  onChange: (v: T) => void;
}) {
  return (
    <fieldset className="mt-3">
      <legend className="text-xs font-semibold uppercase tracking-wide text-zinc-400">{name}</legend>
      <div role="radiogroup" aria-label={name} className="mt-1.5 grid grid-cols-3 gap-1.5">
        {options.map((o) => (
          <button
            key={o}
            type="button"
            role="radio"
            aria-checked={o === value}
            onClick={() => onChange(o)}
            className={cn(
              "rounded-md border border-line px-2 py-1.5 text-xs transition-colors hover:bg-zinc-800",
              o === value && "border-scanner bg-zinc-800 text-scanner",
            )}
          >
            {label(o)}
          </button>
        ))}
      </div>
      <p className="mt-1.5 text-xs text-zinc-400">{help[value]}</p>
    </fieldset>
  );
}

/** Effects level, GPU choice and the battery rule. Settings take effect at once and are remembered. */
export function PerformanceDialog() {
  const open = usePerfStore((s) => s.dialogOpen);
  const setOpen = usePerfStore((s) => s.setDialogOpen);
  const effects = usePerfStore((s) => s.effects);
  const gpu = usePerfStore((s) => s.gpu);
  const autoBattery = usePerfStore((s) => s.autoBattery);
  const setEffects = usePerfStore((s) => s.setEffects);
  const setGpu = usePerfStore((s) => s.setGpu);
  const setAutoBattery = usePerfStore((s) => s.setAutoBattery);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/70" />
        <Dialog.Content className="pop-in fixed z-[1001] top-1/2 left-1/2 w-[26rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-line bg-pane p-4 shadow-2xl">
          <Dialog.Title className="text-sm font-semibold">Performance</Dialog.Title>
          <Dialog.Description className="text-xs text-zinc-400">
            Trade visual effects for CPU and battery. Your OS reduce-motion setting always applies.
          </Dialog.Description>
          <Choice name="Effects" value={effects} options={EFFECTS} help={EFFECT_HELP} onChange={setEffects} />
          <Choice name="Graphics chip" value={gpu} options={GPU_PREFS} help={GPU_HELP} onChange={setGpu} />
          <label className="mt-4 flex items-center gap-2 text-xs">
            <input type="checkbox" checked={autoBattery} onChange={(e) => setAutoBattery(e.target.checked)} />
            Switch to Balanced on battery
          </label>
          <p className="mt-3 text-[11px] text-zinc-500">
            Graphics chip applies the next time the 3D view opens. For the whole app, Windows Settings, System, Display,
            Graphics can pin sivart-desktop.exe to High performance.
          </p>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
