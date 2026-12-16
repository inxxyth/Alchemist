import { BrowserRouter, Route, Routes } from "react-router-dom";
import { appBase } from "./api/client";
import { AuthProvider, RequirePermission, SignIn, useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { LocaleProvider } from "./components/LocaleProvider";
import { UiModeProvider } from "./components/UiModeProvider";
import { HostBridgeProvider } from "./components/plugin/HostBridge";
import { Artifacts } from "./pages/Artifacts";
import { Approvals } from "./pages/Approvals";
import { Chat } from "./pages/Chat";
import { Connectors } from "./pages/Connectors";
import { Operations } from "./pages/Operations";
import { Plugin } from "./pages/Plugin";
import { Templates } from "./pages/Templates";

// Deep purge (owner decision, 2026-12-12): Alan is the product. The
// standalone school-ops screens (Dashboard/Attendance/Clinic/Grading/…)
// are gone; the SPA keeps only Alan's own surfaces — plugin shell, chat,
// operations, artifacts, connectors and templates — over the same
// engine in main.py that Alan's tools call.
function Routing() {
  return (
    <BrowserRouter basename={appBase()}>
      <Routes>
        <Route element={<Layout />}>
          <Route
            index
            element={
              <RequirePermission permission="chat">
                <Plugin />
              </RequirePermission>
            }
          />
          <Route
            path="plugin"
            element={
              <RequirePermission permission="chat">
                <Plugin />
              </RequirePermission>
            }
          />
          <Route
            path="operations"
            element={
              <RequirePermission permission="chat">
                <Operations />
              </RequirePermission>
            }
          />
          <Route
            path="chat"
            element={
              <RequirePermission permission="chat">
                <Chat />
              </RequirePermission>
            }
          />
          <Route
            path="approvals"
            element={
              <RequirePermission permission="chat">
                <Approvals />
              </RequirePermission>
            }
          />
          <Route
            path="artifacts"
            element={
              <RequirePermission permission="chat">
                <Artifacts />
              </RequirePermission>
            }
          />
          <Route
            path="templates"
            element={
              <RequirePermission permission="templates.manage">
                <Templates />
              </RequirePermission>
            }
          />
          <Route
            path="connectors"
            element={
              <RequirePermission permission="chat">
                <Connectors />
              </RequirePermission>
            }
          />
          <Route
            path="*"
            element={
              <RequirePermission permission="chat">
                <Plugin />
              </RequirePermission>
            }
          />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

function AuthenticatedApp() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <main className="splash" aria-busy="true">
        <p>Connecting to Alchemist…</p>
      </main>
    );
  }
  if (!user) return <SignIn />;
  return <Routing />;
}

export function App() {
  return (
    <AuthProvider>
      <LocaleProvider>
        <UiModeProvider>
          {/* Day 18: the signed-launch handshake runs before the router, so an
              embedded plugin can exchange the host assertion and reload into a
              session without a second auth path. */}
          <HostBridgeProvider>
            <AuthenticatedApp />
          </HostBridgeProvider>
        </UiModeProvider>
      </LocaleProvider>
    </AuthProvider>
  );
}
