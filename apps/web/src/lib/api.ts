import type {
  ApprovalRequest,
  ApprovalStatus,
  CalendarConnection,
  CalendarConnections,
  CalendarMonth,
  MonthRefresh,
  CalendarProviders,
  CalendarSources,
  Health,
  ProviderInfo,
  ProviderStatus,
  Run,
  RunDetail,
  SignInKind,
  SignInStart,
  Skill,
  WorkOrderDetail,
  WorkOrderSummary,
} from "./types";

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
  approvals: (status?: ApprovalStatus, limit = 100) =>
    json<ApprovalRequest[]>(`/approvals?limit=${limit}${status ? `&status=${status}` : ""}`),
  approve: (id: string) => json<ApprovalRequest>(`/approvals/${id}/approve`, { method: "POST" }),
  deny: (id: string) => json<ApprovalRequest>(`/approvals/${id}/deny`, { method: "POST" }),
  /** 201 for a new work order, 200 for a duplicate signal; both carry the detail. */
  submitSignal: (text: string) =>
    json<WorkOrderDetail>("/signals", { method: "POST", body: JSON.stringify({ text }) }),
  workOrders: (limit = 100) => json<WorkOrderSummary[]>(`/workorders?limit=${limit}`),
  workOrder: (id: string) => json<WorkOrderDetail>(`/workorders/${id}`),
  executeWorkOrder: (id: string) => json<WorkOrderDetail>(`/workorders/${id}/execute`, { method: "POST" }),
  cancelWorkOrder: (id: string) => json<WorkOrderDetail>(`/workorders/${id}/cancel`, { method: "POST" }),
  reconcileWorkOrder: (id: string) =>
    json<WorkOrderDetail>(`/workorders/${id}/reconcile`, { method: "POST" }),
  calendarProviders: () => json<CalendarProviders>("/calendar/providers"),
  calendarConnections: () => json<CalendarConnections>("/calendar/connections"),
  /** Saves a sign-in app's id (and, for Google, secret). Nothing in the answer repeats them. */
  saveCalendarCredentials: (
    provider: "outlook" | "google",
    credentials: { client_id: string; client_secret?: string; tenant?: string },
  ) =>
    json<ProviderInfo>(`/calendar/providers/${provider}/credentials`, {
      method: "PUT",
      body: JSON.stringify(credentials),
    }),
  removeCalendarCredentials: (provider: "outlook" | "google") =>
    json<ProviderInfo>(`/calendar/providers/${provider}/credentials`, { method: "DELETE" }),
  /** Starts a sign-in; the answer carries the provider's address to open in a browser. */
  connectCalendar: (
    provider: "outlook" | "google",
    request: { label: string; kind?: SignInKind; login_hint?: string | null },
  ) =>
    json<SignInStart>(`/calendar/connections/${provider}`, {
      method: "POST",
      body: JSON.stringify({ ...request, login_hint: request.login_hint || null }),
    }),
  reconnectCalendar: (connectionId: string) =>
    json<SignInStart>(`/calendar/connections/${connectionId}/reconnect`, { method: "POST" }),
  disconnectCalendar: (connectionId: string) =>
    json<{ connection_id: string; status: "removed" }>(`/calendar/connections/${connectionId}`, {
      method: "DELETE",
    }),
  calendarSources: (connectionId: string) =>
    json<CalendarSources>(`/calendar/connections/${connectionId}/calendars`),
  setCalendarEnabled: (connectionId: string, calendarId: string, enabled: boolean) =>
    json<{ id: string; enabled: boolean }>(
      `/calendar/connections/${connectionId}/calendars/${calendarId}`,
      { method: "PATCH", body: JSON.stringify({ enabled }) },
    ),
  createDemoConnection: (label: string, idempotencyKey: string) =>
    json<CalendarConnection>("/calendar/demo-connections", {
      method: "POST",
      body: JSON.stringify({ label, idempotency_key: idempotencyKey }),
    }),
  /** One account's month; a stale month is fetched on the server first. */
  calendarMonth: (month: string, connectionId: string) =>
    json<CalendarMonth>(`/calendar/months/${month}?connection_id=${encodeURIComponent(connectionId)}`),
  /** Outcome codes only; read the month back with calendarMonth. The caller makes the key, one
   * per press, so a retried press is one fetch. */
  refreshCalendarMonth: (month: string, idempotencyKey: string) =>
    json<MonthRefresh>(`/calendar/months/${month}/refresh`, {
      method: "POST",
      body: JSON.stringify({ idempotency_key: idempotencyKey }),
    }),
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
