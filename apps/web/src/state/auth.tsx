import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, api } from "../lib/api";

export type AuthState = "checking" | "in" | "out" | "unreachable";

interface Auth {
  state: AuthState;
  signIn: (token: string) => Promise<void>;
  signOut: () => Promise<void>;
  /** Called when any request answers 401: the session ended. */
  expire: () => void;
}

const AuthContext = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>("checking");

  useEffect(() => {
    api
      .session()
      .then(() => setState("in"))
      .catch((error: unknown) => {
        setState(error instanceof ApiError && error.status === 0 ? "unreachable" : "out");
      });
  }, []);

  const signIn = useCallback(async (token: string) => {
    await api.login(token);
    setState("in");
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // The session was already over, or the API is down: the page signs out either way.
    } finally {
      setState("out");
    }
  }, []);

  const expire = useCallback(() => setState("out"), []);

  const value = useMemo(() => ({ state, signIn, signOut, expire }), [state, signIn, signOut, expire]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): Auth {
  const value = useContext(AuthContext);
  if (value === null) throw new Error("useAuth outside AuthProvider");
  return value;
}
