import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { appBase } from "./api/client";
import { AuthProvider, RequirePermission, SignIn, useAuth } from "./auth/AuthContext";
import { AccessDenied } from "./components/AccessDenied";
import { Layout } from "./components/Layout";
import { LocaleProvider } from "./components/LocaleProvider";
import { UiModeProvider } from "./components/UiModeProvider";
import { HostBridgeProvider } from "./components/plugin/HostBridge";
import { canAccess, homePathFor, navAccess } from "./lib/branding";
import { Audit, Approvals } from "./pages/Approvals";
import { Artifacts } from "./pages/Artifacts";
import { Attendance } from "./pages/Attendance";
import { Chat } from "./pages/Chat";
import { Clinic } from "./pages/Clinic";
import { Compliance } from "./pages/Compliance";
import { Connectors } from "./pages/Connectors";
import { Curriculum } from "./pages/Curriculum";
import { Dashboard } from "./pages/Dashboard";
import { Grading } from "./pages/Grading";
import { MarkBook } from "./pages/MarkBook";
import { Graph } from "./pages/Graph";
import { Operations } from "./pages/Operations";
import { Plugin } from "./pages/Plugin";
import { Register } from "./pages/Register";
import { Substitutes } from "./pages/Substitutes";
import { Templates } from "./pages/Templates";

/**
 * `/` is the leadership dashboard when the role holds policy read; otherwise
 * the user is sent to the home their scopes open (clinic, attendance, grading,
 * outbox, connectors). A role with no readable screen gets the plain-English
 * denial instead of an empty dashboard.
 */
function RoleHome() {
  const { user, permVersion } = useAuth();
  if (canAccess(user, navAccess["/"])) return <Dashboard />;
  const home = homePathFor(user);
  if (home && home !== "/") return <Navigate to={home} replace />;
  return (
    <AccessDenied
      required={navAccess["/"].scopes ?? []}
      role={user?.user.role}
      path="/"
      homePath={home}
      permVersion={permVersion}
    />
  );
}

function Routing() {
  return (
    <BrowserRouter basename={appBase()}>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<RoleHome />} />
          <Route
            path="plugin"
            element={
              <RequirePermission rule={navAccess["/plugin"]}>
                <Plugin />
              </RequirePermission>
            }
          />
          <Route
            path="operations"
            element={
              <RequirePermission rule={navAccess["/operations"]}>
                <Operations />
              </RequirePermission>
            }
          />
          <Route
            path="chat"
            element={
              <RequirePermission rule={navAccess["/chat"]}>
                <Chat />
              </RequirePermission>
            }
          />
          <Route
            path="artifacts"
            element={
              <RequirePermission rule={navAccess["/artifacts"]}>
                <Artifacts />
              </RequirePermission>
            }
          />
          <Route
            path="attendance"
            element={
              <RequirePermission rule={navAccess["/attendance"]}>
                <Attendance />
              </RequirePermission>
            }
          />
          <Route
            path="register"
            element={
              <RequirePermission rule={navAccess["/register"]}>
                <Register />
              </RequirePermission>
            }
          />
          <Route
            path="clinic"
            element={
              <RequirePermission rule={navAccess["/clinic"]}>
                <Clinic />
              </RequirePermission>
            }
          />
          <Route
            path="compliance"
            element={
              <RequirePermission rule={navAccess["/compliance"]}>
                <Compliance />
              </RequirePermission>
            }
          />
          <Route
            path="grading"
            element={
              <RequirePermission rule={navAccess["/grading"]}>
                <Grading />
              </RequirePermission>
            }
          />
          <Route
            path="markbook"
            element={
              <RequirePermission rule={navAccess["/markbook"]}>
                <MarkBook />
              </RequirePermission>
            }
          />
          <Route
            path="curriculum"
            element={
              <RequirePermission rule={navAccess["/curriculum"]}>
                <Curriculum />
              </RequirePermission>
            }
          />
          <Route
            path="substitutes"
            element={
              <RequirePermission rule={navAccess["/substitutes"]}>
                <Substitutes />
              </RequirePermission>
            }
          />
          <Route
            path="approvals"
            element={
              <RequirePermission rule={navAccess["/approvals"]}>
                <Approvals />
              </RequirePermission>
            }
          />
          <Route
            path="templates"
            element={
              <RequirePermission rule={navAccess["/templates"]}>
                <Templates />
              </RequirePermission>
            }
          />
          <Route
            path="connectors"
            element={
              <RequirePermission rule={navAccess["/connectors"]}>
                <Connectors />
              </RequirePermission>
            }
          />
          <Route
            path="audit"
            element={
              <RequirePermission rule={navAccess["/audit"]}>
                <Audit />
              </RequirePermission>
            }
          />
          <Route
            path="graph"
            element={
              <RequirePermission rule={navAccess["/graph"]}>
                <Graph />
              </RequirePermission>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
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
