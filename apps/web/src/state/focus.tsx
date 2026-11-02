import { createContext, useContext, useMemo, useState } from "react";
import type { ReactNode } from "react";

interface Focus {
  /** The run whose live events the right-hand panel follows. */
  runId: string | null;
  setRunId: (id: string | null) => void;
}

const FocusContext = createContext<Focus | null>(null);

export function FocusProvider({ children }: { children: ReactNode }) {
  const [runId, setRunId] = useState<string | null>(null);
  const value = useMemo(() => ({ runId, setRunId }), [runId]);
  return <FocusContext.Provider value={value}>{children}</FocusContext.Provider>;
}

export function useFocus(): Focus {
  const value = useContext(FocusContext);
  if (value === null) throw new Error("useFocus outside FocusProvider");
  return value;
}
