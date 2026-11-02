import { HashRouter, Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/layout/Shell";
import { Notice } from "./components/ui/card";
import { reasonText } from "./lib/reasons";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Runs } from "./pages/Runs";
import { Skills } from "./pages/Skills";
import { AuthProvider, useAuth } from "./state/auth";
import { FocusProvider } from "./state/focus";

function Gate() {
  const { state } = useAuth();
  if (state === "checking") return <p className="p-4 text-muted">Loading…</p>;
  if (state === "unreachable") {
    return (
      <div className="p-4">
        <Notice tone="bad">{reasonText("unreachable")}</Notice>
      </div>
    );
  }
  if (state === "out") return <Login />;
  return (
    <FocusProvider>
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Overview />} />
          <Route path="skills" element={<Skills />} />
          <Route path="runs" element={<Runs />} />
          <Route path="runs/:id" element={<Runs />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </FocusProvider>
  );
}

export function App() {
  return (
    <AuthProvider>
      <HashRouter>
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-10 focus:rounded-md focus:bg-accent focus:px-3 focus:py-2 focus:text-accent-text"
        >
          Skip to content
        </a>
        <Gate />
      </HashRouter>
    </AuthProvider>
  );
}
