import { Check, X } from "lucide-react";
import { projectChecks } from "../../lib/project";
import { cn } from "../../lib/utils";
import { useAgentStore } from "../../store/useAgentStore";
import { useProjectStore } from "../../store/useProjectStore";
import { Frame } from "../ui/frame";

/**
 * Which folder runs and context files use, and whether the API and this app both allow it. The
 * folder choices come from the API's own REPO_ROOTS, so picking one cannot be denied for that reason.
 */
export function ProjectSetup() {
  const project = useAgentStore((s) => s.projectPath);
  const setProject = useAgentStore((s) => s.setProjectPath);
  const apiRoots = useProjectStore((s) => s.apiRoots);
  const desktopRoots = useProjectStore((s) => s.desktopRoots);
  const checks = projectChecks(project, apiRoots, desktopRoots);
  const choices = apiRoots !== null && apiRoots.length > 0 ? apiRoots : desktopRoots;

  return (
    <Frame title="Project" className="h-auto shrink-0" bodyClassName="space-y-2 p-3">
      {choices.length > 0 ? (
        <select
          aria-label="Project folder"
          value={choices.includes(project) ? project : ""}
          onChange={(e) => setProject(e.target.value)}
          className="w-full rounded border border-line bg-canvas p-1.5 font-mono text-xs"
        >
          {!choices.includes(project) && (
            <option value="" disabled>
              {project === "" ? "Choose a folder" : project}
            </option>
          )}
          {choices.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      ) : (
        <p className="text-xs text-zinc-500">No allowed folders known yet.</p>
      )}
      <ul className="space-y-1" aria-label="Project checks">
        {checks.map((c) => (
          <li key={c.text} className={cn("flex items-start gap-1.5 text-[11px]", c.ok ? "text-auditor" : "text-worker")}>
            {c.ok ? <Check size={12} className="mt-0.5 shrink-0" /> : <X size={12} className="mt-0.5 shrink-0" />}
            <span>{c.text}</span>
          </li>
        ))}
      </ul>
    </Frame>
  );
}
