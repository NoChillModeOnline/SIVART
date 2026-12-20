import { spawn, type ChildProcess } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

interface StackInfo {
  baseUrl: string;
  token: string;
  repo: string;
  outside: string;
  vault: string;
}

const START_TIMEOUT_MS = 120_000;
const STOP_TIMEOUT_MS = 20_000;

function repoRoot(): string {
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
}

function waitForReady(stack: ChildProcess): Promise<StackInfo> {
  return new Promise((resolve, reject) => {
    let buffer = "";
    const timer = setTimeout(
      () => reject(new Error("the e2e stack did not become ready in time")),
      START_TIMEOUT_MS,
    );
    stack.stdout?.on("data", (chunk: Buffer) => {
      buffer += chunk.toString();
      const line = buffer.split("\n").find((l) => l.startsWith("READY "));
      if (line !== undefined) {
        clearTimeout(timer);
        resolve(JSON.parse(line.slice("READY ".length)) as StackInfo);
      }
    });
    stack.once("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`the e2e stack exited early (code ${String(code)})`));
    });
  });
}

/** Starts the throwaway stack (own database, API, worker) and returns the function that removes it. */
export default async function globalSetup(): Promise<() => Promise<void>> {
  const stack = spawn("uv", ["run", "--no-sync", "python", "-m", "scripts.e2e_stack"], {
    cwd: repoRoot(),
    stdio: ["pipe", "pipe", "inherit"],
  });
  const info = await waitForReady(stack);
  // Worker processes inherit these; the token never goes into a file or a log.
  process.env["E2E_BASE_URL"] = info.baseUrl;
  process.env["E2E_TOKEN"] = info.token;
  process.env["E2E_REPO"] = info.repo;
  process.env["E2E_OUTSIDE"] = info.outside;
  process.env["E2E_VAULT"] = info.vault;

  return async () => {
    // Closing stdin tells the harness to stop its children and delete the database.
    const exited = new Promise<void>((resolve) => stack.once("exit", () => resolve()));
    stack.stdin?.end();
    const timeout = new Promise<void>((resolve) =>
      setTimeout(() => {
        stack.kill();
        resolve();
      }, STOP_TIMEOUT_MS),
    );
    await Promise.race([exited, timeout]);
  };
}
