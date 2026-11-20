import { HashRouter, Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/layout/Shell";
import { SkipLink } from "./components/layout/SkipLink";
import { Notice } from "./components/ui/card";
import { reasonText } from "./lib/reasons";
import { Approvals } from "./pages/Approvals";
import { Calendar } from "./pages/Calendar";
import { Command } from "./pages/Command";
import { Integrations } from "./pages/Integrations";
import { Login } from "./pages/Login";
import { Workflows } from "./pages/Workflows";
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
          <Route path="command" element={<Command />} />
          <Route path="workflows" element={<Workflows />} />
          <Route path="workflows/:id" element={<Workflows />} />
          <Route path="approvals" element={<Approvals />} />
          <Route path="calendar" element={<Calendar />} />
          <Route path="integrations" element={<Integrations />} />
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
        <SkipLink />
        <Gate />
      </HashRouter>
    </AuthProvider>
  );
}
