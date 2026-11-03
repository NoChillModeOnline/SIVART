import type { Health, ProviderStatus, Run, RunDetail, Skill } from "./types";

/** status 0 means the API could not be reached at all. `detail` is a server reason code. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(`${status}:${detail}`);
    this.status = status;
    this.detail = detail;
  }
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  // Cookie-authenticated writes must carry this; a cross-site form cannot set a custom header.
  if (method !== "GET" && method !== "HEAD") headers.set("X-SIVART-CSRF", "1");
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(path, { ...init, method, headers, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "unreachable");
  }
  if (!response.ok) {
    let detail = "error";
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep the generic code; never surface response bodies
    }
    throw new ApiError(response.status, detail);
  }
  return response;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await (await send(path, init)).json()) as T;
}

export const api = {
  /** Resolves if a valid session cookie exists; rejects with 401 otherwise. */
  session: () => json<{ authenticated: boolean }>("/session"),
  /** The owner token is sent once here and never stored by the page. */
  login: (token: string) =>
    json<{ expires_at: string }>("/session", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  logout: () => json<{ authenticated: boolean }>("/session", { method: "DELETE" }),
  skills: () => json<Skill[]>("/skills"),
  status: () => json<ProviderStatus>("/status"),
  runs: (limit = 50) => json<Run[]>(`/runs?limit=${limit}`),
  run: (id: string) => json<RunDetail>(`/runs/${id}`),
  createRun: (skillId: string, input: Record<string, unknown>) =>
    json<Run>("/runs", { method: "POST", body: JSON.stringify({ skill_id: skillId, input }) }),
  cancel: (id: string) => json<Run>(`/runs/${id}/cancel`, { method: "POST" }),
  stopAll: () => json<{ stopped: number }>("/runs/stop-all", { method: "POST" }),
  artifactText: async (id: string) => (await send(`/artifacts/${id}`)).text(),
  /** Unauthenticated; reports dependency checks. 503 still carries a body worth showing. */
  health: async (): Promise<Health> => {
    try {
      const response = await fetch("/health/ready", { credentials: "same-origin" });
      return (await response.json()) as Health;
    } catch {
      throw new ApiError(0, "unreachable");
    }
  },
};
