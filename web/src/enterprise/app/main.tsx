import { createRoot } from "react-dom/client";
import { useState, type ReactNode } from "react";

import "./app.css";
import "./surfaces/ask-work/ask-work.css";
import { AppErrorBoundary, AppShell } from "./AppShell";
import { EnterpriseApi } from "./api";
import { readRoutePath, type SurfaceDefinition } from "./routes";
import { attachHostMessageListener, createSessionStore, type SessionState } from "./session";
import { AdvancedSurface } from "./surfaces/advanced/AdvancedSurface";
import { AskWorkSurface } from "./surfaces/ask-work/AskWorkSurface";
import { ConnectAdminSurface } from "./surfaces/connect-admin/ConnectAdminSurface";
import { GraphMemorySurface } from "./surfaces/graph-memory/GraphMemorySurface";
import { InvestigateSurface } from "./surfaces/investigate/InvestigateSurface";
import { LibrarySurface } from "./surfaces/library/LibrarySurface";
import { TodaySurface } from "./surfaces/today/TodaySurface";
import { WorkQueueSurface } from "./surfaces/work-queue/WorkQueueSurface";

function ConnectAdminWorkspace({
  actor,
  locale,
}: {
  actor: NonNullable<SessionState["actor"]>;
  locale: SessionState["locale"];
}): ReactNode {
  const [view, setView] = useState<"admin" | "advanced">("admin");
  const labels =
    locale === "ar"
      ? { admin: "إدارة المدرسة", advanced: "العروض المتقدمة" }
      : { admin: "School admin", advanced: "Advanced views" };
  return (
    <div>
      <div className="alan-app-views" role="tablist" aria-label={labels.admin}>
        <button
          type="button"
          role="tab"
          aria-selected={view === "admin"}
          className={
            view === "admin"
              ? "alan-app-button alan-app-button-quiet"
              : "alan-app-button alan-app-button-quiet"
          }
          onClick={() => setView("admin")}
        >
          {labels.admin}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={view === "advanced"}
          className="alan-app-button alan-app-button-quiet"
          onClick={() => setView("advanced")}
        >
          {labels.advanced}
        </button>
      </div>
      {view === "admin" ? (
        <ConnectAdminSurface actor={actor} locale={locale} />
      ) : (
        <AdvancedSurface actor={actor} locale={locale} />
      )}
    </div>
  );
}

function renderConnectedSurface(
  surface: SurfaceDefinition,
  state: SessionState,
): ReactNode {
  if (!state.actor) return null;
  const props = { actor: state.actor, locale: state.locale };
  switch (surface.id) {
    case "today":
      return <TodaySurface {...props} />;
    case "ask-work":
      return <AskWorkSurface {...props} timeoutMs={demoPanel ? 75_000 : undefined} />;
    case "investigate":
      return <InvestigateSurface {...props} />;
    case "work-queue":
      return <WorkQueueSurface {...props} />;
    case "library":
      return <LibrarySurface {...props} />;
    case "graph-memory":
      return <GraphMemorySurface {...props} />;
    case "connect-admin":
      return <ConnectAdminWorkspace {...props} />;
    default:
      return null;
  }
}

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("enterprise app root element is missing");
}

const demoPanel = import.meta.env.VITE_ALAN_TEST_PANEL as string | undefined;
const api = new EnterpriseApi();
const initialLocale =
  typeof document !== "undefined" ? document.documentElement.lang : "en";
const store = createSessionStore({ api, initialLocale });
let currentPath =
  typeof window !== "undefined"
    ? readRoutePath(window.location.hash, window.location.pathname)
    : "/";
const root = createRoot(rootElement);

function syncDocument(locale: string, dir: string): void {
  if (typeof document === "undefined") return;
  const html = document.documentElement;
  if (html.lang !== locale) html.lang = locale;
  if (html.dir !== dir) html.dir = dir;
  const title =
    locale === "ar"
      ? "آلان — مساحة عمل المدرسة"
      : "Alan — School workspace";
  if (document.title !== title) document.title = title;
}

function render(): void {
  const state = store.getState();
  syncDocument(state.locale, state.direction);
  root.render(
    <AppErrorBoundary locale={state.locale}>
      <AppShell
        state={state}
        path={currentPath}
        renderSurface={renderConnectedSurface}
        allowedSurfaces={demoPanel ? ["today", "ask-work", "investigate", "work-queue"] : undefined}
        demoNote={demoPanel && (
          <aside className="alan-app-banner" role="note">
            Use synthetic records only in this shared demo. Gmail and Google Classroom are unavailable.
            {" "}<a href={demoPanel} target="_blank" rel="noopener noreferrer">Open the ERP testing panel</a>
            {" "}to trigger a sentinel and watch Alan investigate and prepare a follow-up.
            {currentPath === "/ask-work" && (
              <p>Try “What is the attendance rate for grade 8?” in Chat / Research.
                In Work, try “Review Grade 8 attendance and prepare an internal follow-up task.”</p>
            )}
          </aside>
        )}
        onNavigate={navigate}
        onToggleLocale={() => {
          store.setLocale(store.getState().locale === "ar" ? "en" : "ar");
        }}
        onRetry={() => {
          void store.bootstrap();
        }}
        onVerify={() => {
          void store.verify();
        }}
        onRevoke={() => {
          void store.revoke();
        }}
      />
    </AppErrorBoundary>,
  );
}

function navigate(path: string): void {
  currentPath = path;
  if (typeof window !== "undefined") {
    const target = `#${path}`;
    if (window.location.hash !== target) {
      try {
        window.location.hash = target;
      } catch {
        /* The route still updates in memory if the environment blocks hash changes. */
      }
    }
  }
  render();
}

store.subscribe(() => {
  render();
});

attachHostMessageListener(store);

if (typeof window !== "undefined") {
  window.addEventListener("hashchange", () => {
    currentPath = readRoutePath(window.location.hash, window.location.pathname);
    render();
  });
}

render();
void store.bootstrap();

if (
  import.meta.env.PROD &&
  !demoPanel &&
  typeof navigator !== "undefined" &&
  "serviceWorker" in navigator
) {
  try {
    void navigator.serviceWorker
      .register("./service-worker.js")
      .catch(() => {
        /* Offline shell caching is optional; never log or block the workspace. */
      });
  } catch {
    /* Ignore registration failures in restricted frames. */
  }
}
