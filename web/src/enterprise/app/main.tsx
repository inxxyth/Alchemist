import { createRoot } from "react-dom/client";

import "./app.css";
import { AppErrorBoundary, AppShell } from "./AppShell";
import { EnterpriseApi } from "./api";
import { readRoutePath } from "./routes";
import { attachHostMessageListener, createSessionStore } from "./session";

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("enterprise app root element is missing");
}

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
