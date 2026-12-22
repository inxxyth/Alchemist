import {
  Component,
  type ErrorInfo,
  type MouseEvent,
  type ReactNode,
} from "react";

import { plainErrorMessage } from "./api";
import {
  appT,
  direction,
  greetingLabel,
  noticeMessage,
  pickText,
  resolveLocale,
  type Locale,
} from "./i18n";
import {
  resolveRoute,
  surfaceDescription,
  surfaceLabel,
  visibleSurfaces,
  type SurfaceDefinition,
  type SurfaceId,
} from "./routes";
import type { SessionState } from "./session";

export interface AppShellProps {
  state: SessionState;
  path?: string;
  onNavigate?: (path: string) => void;
  onToggleLocale?: () => void;
  onRetry?: () => void;
  onVerify?: () => void;
  onRevoke?: () => void;
  renderSurface?: (surface: SurfaceDefinition, state: SessionState) => ReactNode;
  demoNote?: ReactNode;
  allowedSurfaces?: readonly SurfaceId[];
}

const noop = (): void => {};

function BrandMark() {
  return (
    <span className="alan-app-mark" aria-hidden="true">
      <svg viewBox="0 0 32 32" width="28" height="28" focusable="false">
        <rect x="1" y="1" width="30" height="30" rx="9" fill="currentColor" />
        <path
          d="M9 23 15.2 8h1.6L23 23h-3.3l-1.2-3.1h-5l-1.2 3.1H9Zm5.4-5.8h3.2L16 12.6l-1.6 4.6Z"
          fill="var(--alan-app-mark-ink, #f5f2ea)"
        />
        <circle cx="24.5" cy="8.5" r="2.2" fill="var(--alan-app-coral, #e05a3a)" />
      </svg>
    </span>
  );
}

function LoadingState({ locale }: { locale: Locale }) {
  return (
    <section className="alan-app-state" role="status" aria-live="polite" data-state="loading">
      <div className="alan-app-spinner" aria-hidden="true" />
      <h1 className="alan-app-state-title">{appT("loadingTitle", locale)}</h1>
      <p className="alan-app-state-body">{appT("loadingBody", locale)}</p>
    </section>
  );
}

function ErrorState({
  locale,
  code,
  onRetry,
}: {
  locale: Locale;
  code: string | null;
  onRetry: () => void;
}) {
  const safeCode = code && code.trim() ? code : "UNKNOWN_ERROR";
  return (
    <section
      className="alan-app-state alan-app-state-error"
      role="alert"
      data-state="error"
      data-error-code={safeCode}
    >
      <h1 className="alan-app-state-title">{appT("errorTitle", locale)}</h1>
      <p className="alan-app-state-body">{plainErrorMessage(safeCode, locale)}</p>
      <div className="alan-app-actions">
        <button type="button" className="alan-app-button" onClick={onRetry}>
          {appT("retry", locale)}
        </button>
      </div>
    </section>
  );
}

function ExpiredState({ locale, onRetry }: { locale: Locale; onRetry: () => void }) {
  return (
    <section className="alan-app-state" role="alert" data-state="expired">
      <h1 className="alan-app-state-title">{appT("expiredTitle", locale)}</h1>
      <p className="alan-app-state-body">{appT("expiredBody", locale)}</p>
      <div className="alan-app-actions">
        <button type="button" className="alan-app-button" onClick={onRetry}>
          {appT("checkSignIn", locale)}
        </button>
      </div>
    </section>
  );
}

function AnonymousState({
  locale,
  embedded,
  onRetry,
}: {
  locale: Locale;
  embedded: boolean;
  onRetry: () => void;
}) {
  return (
    <section className="alan-app-state" data-state="anonymous">
      <h1 className="alan-app-state-title">{appT("anonymousTitle", locale)}</h1>
      <p className="alan-app-state-body">
        {appT(embedded ? "anonymousEmbedBody" : "anonymousBody", locale)}
      </p>
      <div className="alan-app-actions">
        <button type="button" className="alan-app-button" onClick={onRetry}>
          {appT("checkSignIn", locale)}
        </button>
      </div>
    </section>
  );
}

function SectionSwitch({
  locale,
  surfaces,
  current,
  onNavigate,
}: {
  locale: Locale;
  surfaces: readonly SurfaceDefinition[];
  current: SurfaceDefinition;
  onNavigate: (path: string) => void;
}) {
  const next = surfaces.find((surface) => surface.id !== current.id);
  if (!next) return null;
  const label = pickText(
    { en: `Open ${surfaceLabel(next, "en")}`, ar: `افتح ${surfaceLabel(next, "ar")}` },
    locale,
  );
  return (
    <div className="alan-app-actions">
      <button
        type="button"
        className="alan-app-button alan-app-button-quiet"
        onClick={() => onNavigate(next.path)}
      >
        {label}
      </button>
    </div>
  );
}

function RouteContent({
  state,
  path,
  locale,
  onNavigate,
  renderSurface,
  available,
  restrictSurfaces,
}: {
  state: SessionState;
  path: string;
  locale: Locale;
  onNavigate: (path: string) => void;
  available: SurfaceDefinition[];
  restrictSurfaces: boolean;
  renderSurface?: (surface: SurfaceDefinition, state: SessionState) => ReactNode;
}) {
  const route = resolveRoute(path, state.flags);

  if (route.kind === "not-found" || (restrictSurfaces && !available.some((surface) => surface.id === route.surface.id))) {
    const fallback = available[0];
    return (
      <section className="alan-app-state" data-route="not-found">
        <h1 className="alan-app-state-title">{appT("notFoundTitle", locale)}</h1>
        <p className="alan-app-state-body">{appT("notFoundBody", locale)}</p>
        {fallback ? (
          <div className="alan-app-actions">
            <button
              type="button"
              className="alan-app-button"
              onClick={() => onNavigate(fallback.path)}
            >
              {appT("goToFirstSection", locale)}
            </button>
          </div>
        ) : null}
      </section>
    );
  }

  const { surface, reason } = route;
  if (reason === "flag-disabled") {
    return (
      <section
        className="alan-app-panel alan-app-panel-unavailable"
        data-surface={surface.id}
        data-unavailable-reason="flag-disabled"
        data-refusal-code="FEATURE_NOT_ENABLED"
        aria-labelledby="alan-app-surface-title"
      >
        <p className="alan-app-eyebrow">{surfaceLabel(surface, locale)}</p>
        <h1 className="alan-app-panel-title" id="alan-app-surface-title">
          {appT("flagDisabledTitle", locale)}
        </h1>
        <p className="alan-app-panel-body">{appT("flagDisabledBody", locale)}</p>
        <div className="alan-app-next">
          <h2 className="alan-app-next-title">{appT("nextStepsLabel", locale)}</h2>
          <p className="alan-app-next-body">{appT("flagDisabledNext", locale)}</p>
        </div>
        <SectionSwitch
          locale={locale}
          surfaces={available}
          current={surface}
          onNavigate={onNavigate}
        />
      </section>
    );
  }

  const connected = renderSurface ? renderSurface(surface, state) : null;
  if (connected) return <>{connected}</>;

  return (
    <section
      className="alan-app-panel"
      data-surface={surface.id}
      data-unavailable-reason="not-connected"
      data-refusal-code="SURFACE_NOT_CONNECTED"
      aria-labelledby="alan-app-surface-title"
    >
      <p className="alan-app-eyebrow">{appT("unavailableLabel", locale)}</p>
      <h1 className="alan-app-panel-title" id="alan-app-surface-title">
        {surfaceLabel(surface, locale)}
      </h1>
      <p className="alan-app-panel-body">{surfaceDescription(surface, locale)}</p>
      <div className="alan-app-next">
        <h2 className="alan-app-next-title">{appT("notConnectedTitle", locale)}</h2>
        <p className="alan-app-next-body">{appT("notConnectedBody", locale)}</p>
      </div>
      <div className="alan-app-next">
        <h2 className="alan-app-next-title">{appT("nextStepsLabel", locale)}</h2>
        <p className="alan-app-next-body">{appT("notConnectedNext", locale)}</p>
      </div>
      <SectionSwitch
        locale={locale}
        surfaces={available}
        current={surface}
        onNavigate={onNavigate}
      />
    </section>
  );
}

export function AppShell({
  state,
  path = "/",
  onNavigate,
  onToggleLocale,
  onRetry,
  onVerify,
  onRevoke,
  renderSurface,
  demoNote,
  allowedSurfaces,
}: AppShellProps) {
  const locale = state.locale;
  const dir = state.direction;
  const surfaces = visibleSurfaces(state.flags).filter(
    (surface) => !allowedSurfaces || allowedSurfaces.includes(surface.id),
  );
  const route = resolveRoute(path, state.flags);
  const currentPath = route.kind === "unavailable" ? route.surface.path : null;
  const navigate = onNavigate ?? noop;
  const retry = onRetry ?? noop;
  const toggleLocale = onToggleLocale ?? noop;
  const verify = onVerify ?? noop;
  const revoke = onRevoke ?? noop;
  const notice = noticeMessage(state.notice, locale);
  const greeting = greetingLabel(state.actor, locale, state.phase);

  const handleNavClick = (
    event: MouseEvent<HTMLAnchorElement>,
    surface: SurfaceDefinition,
  ): void => {
    if (!onNavigate) return;
    event.preventDefault();
    onNavigate(surface.path);
  };

  return (
    <div
      className="alan-app-shell"
      lang={locale}
      dir={dir}
      data-locale={locale}
      data-dir={dir}
      data-session-phase={state.phase}
    >
      <a className="alan-app-skip-link" href="#alan-app-main">
        {appT("skipLink", locale)}
      </a>

      <header className="alan-app-header">
        <div className="alan-app-brand">
          <BrandMark />
          <span className="alan-app-brand-text">
            <span className="alan-app-brand-name">ALAN</span>
            <span className="alan-app-brand-sub">{appT("brandSub", locale)}</span>
          </span>
        </div>

        <div className="alan-app-header-actions">
          <span
            className={
              state.phase === "authenticated"
                ? "alan-app-greeting"
                : "alan-app-greeting alan-app-greeting-muted"
            }
            data-greeting
          >
            {greeting}
          </span>

          {state.phase === "authenticated" ? (
            <div className="alan-app-session-buttons">
              <button
                type="button"
                className="alan-app-button alan-app-button-quiet"
                onClick={verify}
                disabled={state.busy}
              >
                {appT("verifySession", locale)}
              </button>
              <button
                type="button"
                className="alan-app-button alan-app-button-quiet"
                onClick={revoke}
                disabled={state.busy}
              >
                {appT("signOut", locale)}
              </button>
            </div>
          ) : null}

          <button
            type="button"
            className="alan-app-lang-toggle"
            onClick={toggleLocale}
            aria-label={appT("languageToggleLabel", locale)}
          >
            <span lang={locale === "ar" ? "en" : "ar"}>
              {appT("languageToggle", locale)}
            </span>
          </button>
        </div>
      </header>

      <div className="alan-app-body">
        <nav className="alan-app-nav" aria-label={appT("navLabel", locale)}>
          <p className="alan-app-nav-title">{appT("navTitle", locale)}</p>
          {surfaces.length === 0 ? (
            <p className="alan-app-nav-empty">{appT("navEmpty", locale)}</p>
          ) : (
            <ul className="alan-app-nav-list">
              {surfaces.map((surface) => {
                const isCurrent = currentPath === surface.path;
                return (
                  <li key={surface.id} className="alan-app-nav-item">
                    <a
                      className={
                        isCurrent
                          ? "alan-app-nav-link alan-app-nav-link-current"
                          : "alan-app-nav-link"
                      }
                      href={`#${surface.path}`}
                      aria-current={isCurrent ? "page" : undefined}
                      data-surface={surface.id}
                      onClick={(event) => handleNavClick(event, surface)}
                    >
                      <span className="alan-app-nav-label">
                        {surfaceLabel(surface, locale)}
                      </span>
                    </a>
                  </li>
                );
              })}
            </ul>
          )}
        </nav>

        <main
          id="alan-app-main"
          className="alan-app-main"
          tabIndex={-1}
          aria-busy={state.busy ? "true" : undefined}
        >
          {demoNote}
          {state.phase !== "booting" && notice && state.notice !== "signed_in" ? (
            <div className="alan-app-banner" role="status" aria-live="polite">
              {notice}
            </div>
          ) : null}

          {state.phase !== "booting" &&
          state.phase !== "error" &&
          state.errorCode ? (
            <div
              className="alan-app-alert"
              role="alert"
              data-error-code={state.errorCode}
            >
              {plainErrorMessage(state.errorCode, locale)}
            </div>
          ) : null}

          {state.phase === "booting" ? <LoadingState locale={locale} /> : null}
          {state.phase === "error" ? (
            <ErrorState locale={locale} code={state.errorCode} onRetry={retry} />
          ) : null}
          {state.phase === "expired" ? (
            <ExpiredState locale={locale} onRetry={retry} />
          ) : null}
          {state.phase === "anonymous" ? (
            <AnonymousState
              locale={locale}
              embedded={state.hostEmbed?.enabled === true}
              onRetry={retry}
            />
          ) : null}
          {state.phase === "authenticated" ? (
            <RouteContent
              state={state}
              path={path}
              locale={locale}
              onNavigate={navigate}
              renderSurface={renderSurface}
              available={surfaces}
              restrictSurfaces={Boolean(allowedSurfaces)}
            />
          ) : null}
        </main>
      </div>
    </div>
  );
}

export interface ErrorFallbackProps {
  locale?: string | null;
  onReset?: () => void;
}

export function ErrorFallback({ locale, onReset }: ErrorFallbackProps) {
  const loc = resolveLocale(locale);
  const reset =
    onReset ??
    (() => {
      if (typeof window !== "undefined") window.location.reload();
    });
  return (
    <div
      className="alan-app-shell alan-app-error-fallback"
      lang={loc}
      dir={direction(loc)}
      role="alert"
    >
      <div className="alan-app-state">
        <h1 className="alan-app-state-title">{appT("errorBoundaryTitle", loc)}</h1>
        <p className="alan-app-state-body">{appT("errorBoundaryBody", loc)}</p>
        <div className="alan-app-actions">
          <button type="button" className="alan-app-button" onClick={reset}>
            {appT("reload", loc)}
          </button>
        </div>
      </div>
    </div>
  );
}

interface ErrorBoundaryProps {
  children: ReactNode;
  locale?: string | null;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

export class AppErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(_error: unknown, _info: ErrorInfo): void {
    // The fallback shows plain language; no stack, tokens or PII are logged.
  }

  render() {
    if (this.state.hasError) {
      return (
        <ErrorFallback
          locale={this.props.locale}
          onReset={() => this.setState({ hasError: false })}
        />
      );
    }
    return this.props.children;
  }
}
