import { cn } from "../../lib/utils";
import { useUiStore, type DagView } from "../../store/useUiStore";

const VIEWS: readonly DagView[] = ["2d", "3d"];

/** A small 2D / 3D switch for the pipeline pane. */
export function DagViewSwitch() {
  const view = useUiStore((s) => s.dagView);
  const setView = useUiStore((s) => s.setDagView);
  return (
    <div role="radiogroup" aria-label="Pipeline view" className="flex rounded-md border border-line bg-canvas/60 p-0.5">
      {VIEWS.map((v) => (
        <button
          key={v}
          role="radio"
          aria-checked={view === v}
          onClick={() => setView(v)}
          className={cn(
            "cursor-pointer rounded px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider transition-colors",
            view === v ? "bg-scanner/20 text-scanner" : "text-zinc-400 hover:text-zinc-100",
          )}
        >
          {v}
        </button>
      ))}
    </div>
  );
}
