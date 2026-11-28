import { BrowserRouter, Route, Routes } from "react-router-dom";
import { appBase } from "./api/client";
import { AuthProvider, RequirePermission, SignIn, useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { LocaleProvider } from "./components/LocaleProvider";
import { UiModeProvider } from "./components/UiModeProvider";
import { HostBridgeProvider } from "./components/plugin/HostBridge";
import { Agent } from "./pages/Agent";
import { Audit, Approvals } from "./pages/Approvals";
import { Artifacts } from "./pages/Artifacts";
import { Attendance } from "./pages/Attendance";
import { Chat } from "./pages/Chat";
import { Clinic } from "./pages/Clinic";
import { Compliance } from "./pages/Compliance";
import { Connectors } from "./pages/Connectors";
import { Curriculum } from "./pages/Curriculum";
import { Dashboard } from "./pages/Dashboard";
import { Executive } from "./pages/Executive";
import { Grading } from "./pages/Grading";
import { Graph } from "./pages/Graph";
import { Plugin } from "./pages/Plugin";
import { Sinker } from "./pages/Sinker";
import { Substitutes } from "./pages/Substitutes";
import { Templates } from "./pages/Templates";

function Routing() {
  return (
    <BrowserRouter basename={appBase()}>
      <Routes>
        <Route element={<Layout />}>
          <Route
            index
            element={
              <RequirePermission permission="dashboard">
                <Dashboard />
              </RequirePermission>
            }
          />
          <Route
            path="agent"
            element={
              <RequirePermission permission="executive">
                <Agent />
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
            path="chat"
            element={
              <RequirePermission permission="chat">
                <Chat />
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
            path="attendance"
            element={
              <RequirePermission permission="approvals">
                <Attendance />
              </RequirePermission>
            }
          />
          <Route
            path="clinic"
            element={
              <RequirePermission permission="clinic">
                <Clinic />
              </RequirePermission>
            }
          />
          <Route
            path="compliance"
            element={
              <RequirePermission permission="compliance">
                <Compliance />
              </RequirePermission>
            }
          />
          <Route
            path="grading"
            element={
              <RequirePermission permission="curriculum">
                <Grading />
              </RequirePermission>
            }
          />
          <Route
            path="curriculum"
            element={
              <RequirePermission permission="curriculum">
                <Curriculum />
              </RequirePermission>
            }
          />
          <Route
            path="substitutes"
            element={
              <RequirePermission permission="substitutes">
                <Substitutes />
              </RequirePermission>
            }
          />
          <Route
            path="executive"
            element={
              <RequirePermission permission="executive">
                <Executive />
              </RequirePermission>
            }
          />
          <Route
            path="sinker"
            element={
              <RequirePermission permission="approvals">
                <Sinker />
              </RequirePermission>
            }
          />
          <Route
            path="approvals"
            element={
              <RequirePermission permission="approvals">
                <Approvals />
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
            path="audit"
            element={
              <RequirePermission permission="audit">
                <Audit />
              </RequirePermission>
            }
          />
          <Route
            path="graph"
            element={
              <RequirePermission permission="graph">
                <Graph />
              </RequirePermission>
            }
          />
          <Route path="*" element={<Dashboard />} />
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
