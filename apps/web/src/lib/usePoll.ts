import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";
import { useAuth } from "../state/auth";

export interface Poll<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

/** Load once, then refresh every `ms` while the tab is visible. A 401 ends the session. */
export function usePoll<T>(load: () => Promise<T>, ms: number): Poll<T> {
  const { expire } = useAuth();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const loader = useRef(load);
  loader.current = load;

  const run = useCallback(async () => {
    try {
      setData(await loader.current());
      setError(null);
    } catch (caught: unknown) {
      const apiError = caught instanceof ApiError ? caught : new ApiError(0, "unreachable");
      if (apiError.status === 401) expire();
      setError(apiError);
    } finally {
      setLoading(false);
    }
  }, [expire]);

  useEffect(() => {
    void run();
    const timer = window.setInterval(() => {
      if (!document.hidden) void run();
    }, ms);
    return () => window.clearInterval(timer);
  }, [run, ms]);

  return { data, error, loading, reload: () => void run() };
}
