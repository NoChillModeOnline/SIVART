import { useState } from "react";
import type { FormEvent } from "react";
import { ApiError } from "../lib/api";
import { useAuth } from "../state/auth";
import { Button } from "../components/ui/button";
import { Card, Notice } from "../components/ui/card";

export function loginMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Sign-in failed.";
  if (error.status === 401) return "That token was not accepted.";
  if (error.status === 429) return "Too many attempts. Wait a minute and try again.";
  if (error.status === 503) return "The owner API is disabled: OWNER_API_TOKEN is not set on the server.";
  if (error.status === 0) return "The SIVART API is not reachable.";
  return "Sign-in failed.";
}

export function Login() {
  const { signIn } = useAuth();
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await signIn(token);
    } catch (caught: unknown) {
      setError(loginMessage(caught));
    } finally {
      setToken(""); // the token lives only in this field, and only until submit
      setBusy(false);
    }
  };

  return (
    <div className="flex h-full items-center justify-center p-4">
      <Card className="w-full max-w-sm p-7">
        <h1 className="mb-1 flex items-center gap-3 text-3xl tracking-[0.14em]">
          <span aria-hidden="true" className="live-dot text-accent" />
          SIVART
        </h1>
        <p className="mb-4 text-muted">Sign in with the owner token from your server configuration.</p>
        <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1">
            <span>Owner token</span>
            <input
              type="password"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              autoComplete="off"
              spellCheck={false}
              required
              className="rounded-lg border border-border bg-panel-2/70 px-3 py-2 backdrop-blur"
            />
          </label>
          {error && <Notice tone="bad">{error}</Notice>}
          <Button type="submit" variant="primary" disabled={busy || token === ""}>
            {busy ? "Signing in…" : "Sign in"}
          </Button>
        </form>
      </Card>
    </div>
  );
}
