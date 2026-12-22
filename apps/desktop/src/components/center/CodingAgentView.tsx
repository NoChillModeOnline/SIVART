import { Channel, invoke, isTauri } from "@tauri-apps/api/core";
import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import { useEffect, useRef, useState } from "react";
import { displayPath } from "../../lib/project";
import { useAgentStore } from "../../store/useAgentStore";
import "@xterm/xterm/css/xterm.css";

const errors: Record<string, string> = {
  coding_agent_not_installed: "Install the selected CLI and make sure it is on PATH.",
  path_denied: "Select a project inside a desktop-approved root.",
  path_unreadable: "Select an accessible project folder.",
  terminal_already_running: "A coding session is already running.",
};

const CLIENTS = [
  { id: "claude", label: "Claude Code — code exploration, implementation, architecture, and design" },
  { id: "codex", label: "Codex — coding, debugging, tests, architecture, and design" },
  { id: "gemini", label: "Gemini (Antigravity CLI) — image, video, and web design" },
];

export default function CodingAgentView({ active }: { active: boolean }) {
  const path = useAgentStore((state) => state.projectPath);
  const host = useRef<HTMLDivElement>(null);
  const terminal = useRef<Terminal | null>(null);
  const running = useRef(false);
  const generation = useRef(0);
  const inputQueue = useRef(Promise.resolve());
  const [agent, setAgent] = useState("claude");
  const [status, setStatus] = useState<"idle" | "starting" | "running" | "stopping">("idle");
  const [error, setError] = useState("");
  const native = isTauri();
  const [installed, setInstalled] = useState<Record<string, boolean> | null>(null);

  // Which clients are on PATH. Until it answers (or if it fails) every client stays selectable.
  useEffect(() => {
    if (!native) return;
    invoke<unknown>("list_coding_agents")
      .then((list) => {
        if (!Array.isArray(list)) return;
        const found: Record<string, boolean> = {};
        for (const item of list as { id?: unknown; installed?: unknown }[]) {
          if (typeof item.id === "string") found[item.id] = item.installed === true;
        }
        setInstalled(found);
        setAgent((current) => (found[current] === false ? (CLIENTS.find((c) => found[c.id])?.id ?? current) : current));
      })
      .catch(() => undefined);
  }, [native]);

  /** Output from the native session, for the run `id`; an empty chunk means the session ended. */
  function listen(id: number): Channel<number[]> {
    const output = new Channel<number[]>();
    output.onmessage = (bytes) => {
      const term = terminal.current;
      if (id !== generation.current || term === null) return;
      if (bytes.length === 0) {
        running.current = false;
        setStatus("idle");
        term.writeln("\r\nSession ended.");
      } else {
        term.write(Uint8Array.from(bytes));
      }
    };
    return output;
  }

  useEffect(() => {
    if (!native || host.current === null) return;
    const element = host.current;
    const term = new Terminal({ scrollback: 3000, cursorBlink: true });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(element);
    terminal.current = term;
    const resize = () => {
      if (element.offsetWidth === 0 || element.offsetHeight === 0) return;
      fit.fit();
      if (running.current) {
        void invoke("resize_coding_agent", { rows: term.rows, cols: term.cols }).catch(() => {});
      }
    };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    const input = term.onData((data) => {
      if (!running.current) return;
      const id = generation.current;
      inputQueue.current = inputQueue.current.then(async () => {
        if (id === generation.current && running.current) {
          try {
            await invoke("write_coding_agent", { input: data });
          } catch {
            if (id === generation.current) setError("The terminal did not accept the last input.");
          }
        }
      });
    });
    resize();
    // A reloaded page finds the session still running in the native side and takes it back.
    const id = ++generation.current;
    invoke<{ agent: string; path: string }>("attach_coding_agent", { output: listen(id) })
      .then((session) => {
        if (id !== generation.current) return;
        running.current = true;
        setAgent(session.agent);
        setStatus("running");
        resize();
      })
      .catch(() => {});
    // No stop here: unmounting the view must not end a session the owner is using. Stop and closing the window end it.
    return () => {
      generation.current += 1;
      running.current = false;
      observer.disconnect();
      input.dispose();
      term.dispose();
      terminal.current = null;
    };
  }, [native]);

  async function start() {
    const term = terminal.current;
    if (term === null) return;
    const id = ++generation.current;
    setError("");
    setStatus("starting");
    term.reset();
    const output = listen(id);
    running.current = true;
    try {
      await invoke("start_coding_agent", { agent, path, rows: term.rows, cols: term.cols, output });
      if (id !== generation.current) {
        await invoke("stop_coding_agent");
      } else if (running.current) {
        setStatus("running");
        term.focus();
      }
    } catch (reason) {
      if (id !== generation.current) return;
      running.current = false;
      setStatus("idle");
      setError(errors[String(reason)] ?? "Could not start the coding session.");
    }
  }

  async function stop() {
    ++generation.current;
    running.current = false;
    setStatus("stopping");
    try {
      await invoke("stop_coding_agent");
    } catch {
      setError("Could not stop the coding session.");
    } finally {
      setStatus("idle");
    }
  }

  return (
    <div role="tabpanel" aria-label="Coding agents" hidden={!active} className={active ? "flex h-full flex-col" : ""}>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-2 py-1 text-xs">
        <label>
          Coding client{" "}
          <select value={agent} onChange={(event) => setAgent(event.target.value)} disabled={status !== "idle"} className="rounded bg-canvas p-1">
            {CLIENTS.map((c) => {
              const missing = installed?.[c.id] === false;
              return (
                <option key={c.id} value={c.id} disabled={missing}>
                  {c.label}
                  {missing ? " (not installed)" : ""}
                </option>
              );
            })}
          </select>
        </label>
        <button className="rounded border border-line px-2 py-1" disabled={!native || !path || status !== "idle"} onClick={() => void start()}>Start</button>
        <button className="rounded border border-line px-2 py-1" disabled={status !== "running"} onClick={() => void stop()}>Stop</button>
        <span className="min-w-0 flex-1 truncate text-zinc-400" title={displayPath(path)}>{displayPath(path) || "Select an approved project folder"}</span>
        <button className="rounded border border-line px-2 py-1" disabled={!native} onClick={() => {
          setError("");
          void invoke("open_perplexity").catch(() => setError("Could not open Perplexity in your browser."));
        }}>Perplexity — web research ↗</button>
        {!native && <span>Available in the native desktop app.</span>}
        {error && <span role="alert" className="text-amber-300">{error}</span>}
      </div>
      <div ref={host} className="min-h-0 flex-1 bg-canvas p-1" onKeyDown={(event) => event.stopPropagation()} />
    </div>
  );
}
