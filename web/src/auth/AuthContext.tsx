import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { ApiError, api, clearSession } from "../api/client";
import type { MeResponse } from "../api/types";
import { AccessDenied } from "../components/AccessDenied";
import {
  branding,
  canAccess,
  homePathFor,
  translate,
  type AccessRule,
} from "../lib/branding";

export interface AuthContextValue {
  user: MeResponse | null;
  loading: boolean;
  error: unknown;
  /**
   * Effective RBAC scopes from `/me`, or null while the backend has not
   * shipped the field yet. Null means readers must use the legacy
   * `permissions` fallback; an empty array means "signed in, no keys".
   */
  scopes: string[] | null;
  permVersion: number | null;
  roles: string[];
  signInWithKey: (key: string) => Promise<boolean>;
  signOut: () => Promise<void>;
}

/** Exported for the route-denial test; production reads it via `useAuth`. */
export const AuthContext = createContext<AuthContextValue | null>(null);

let bootstrapPromise: Promise<MeResponse | null> | null = null;

async function bootstrap(): Promise<MeResponse | null> {
  if (!bootstrapPromise) {
    bootstrapPromise = (async () => {
      const hash = window.location.hash.replace(/^#/, "");
      const params = new URLSearchParams(hash);
      if (hash) {
        // Remove the one-time launch assertion before any network call so it
        // never survives in history, bookmarks, or a shared URL.
        window.history.replaceState(
          null,
          "",
          window.location.pathname + window.location.search,
        );
      }
      const host = await api.hostConfig().catch(() => null);
      const param = host?.launch.param ?? "launch";
      const assertion = params.get(param);
      if (assertion) {
        await api.exchangeLaunch(assertion, host?.launch.exchange_path);
      }
      try {
        return await api.me();
      } catch (problem) {
        if (problem instanceof ApiError && problem.status === 401) return null;
        throw problem;
      }
    })();
  }
  return bootstrapPromise;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<MeResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  function expireSession() {
    bootstrapPromise = null;
    clearSession();
    setUser(null);
  }

  useEffect(() => {
    window.addEventListener("msoe:auth-expired", expireSession);
    return () => window.removeEventListener("msoe:auth-expired", expireSession);
    // expireSession closes over stable setters and module state only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    let active = true;
    bootstrap()
      .then((result) => {
        if (active) setUser(result);
      })
      .catch((problem) => {
        if (active) setError(problem);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  // A role change bumps `perm_version`; refetching `/me` whenever the window
  // regains focus keeps navigation, routes and buttons inside the current
  // house without a reload. A 401 here signs the tab out like any other call.
  useEffect(() => {
    if (!user) return;
    let active = true;
    const refresh = () => {
      if (document.visibilityState === "hidden") return;
      void api
        .me()
        .then((fresh) => {
          if (!active) return;
          setError(null);
          setUser(fresh);
        })
        .catch((problem) => {
          if (!active) return;
          if (problem instanceof ApiError && problem.status === 401) {
            bootstrapPromise = null;
            clearSession();
            setUser(null);
          } else {
            setError(problem);
          }
        });
    };
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      active = false;
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
    // A new sign-in is the only reason to re-register; scope changes arrive
    // through `refresh` itself.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.user.person_id]);

  async function signInWithKey(key: string): Promise<boolean> {
    setError(null);
    try {
      await api.createSession(key);
      setUser(await api.me());
      return true;
    } catch (problem) {
      setError(problem);
      return false;
    }
  }

  async function signOut(): Promise<void> {
    try {
      await api.logout();
    } catch {
      // A stale cookie must not block the local sign-out.
    }
    bootstrapPromise = null;
    setUser(null);
  }

  const scopes = user && Array.isArray(user.scopes) ? user.scopes : null;
  const permVersion = user?.perm_version ?? null;
  const roles = user?.roles ?? [];

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        error,
        scopes,
        permVersion,
        roles,
        signInWithKey,
        signOut,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}

export function RequirePermission({
  permission,
  rule,
  children,
}: {
  /** A `domain:action` scope, e.g. "clinic:read". */
  permission?: string;
  /** Full gate with legacy fallback and any-approver rules. */
  rule?: AccessRule;
  children: ReactNode;
}) {
  const { user, permVersion } = useAuth();
  const location = useLocation();
  const access =
    rule ??
    (permission
      ? {
          scopes: [permission],
          // A caller still passing a flat permission keeps the old fallback
          // until every call site moves to `domain:action`.
          legacy: permission.includes(":") ? undefined : permission,
        }
      : null);
  if (canAccess(user, access)) return <>{children}</>;
  const required = [
    ...(access?.scopes ?? []),
    ...(access?.anyApprove ? ["domain:approve"] : []),
  ];
  return (
    <AccessDenied
      required={required}
      role={user?.user.role}
      path={location.pathname}
      homePath={homePathFor(user)}
      permVersion={permVersion}
    />
  );
}

export function SignIn() {
  const { signInWithKey, error } = useAuth();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const t = (keyName: Parameters<typeof translate>[1]) =>
    translate(branding.defaultLocale, keyName);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setFailed(false);
    const ok = await signInWithKey(key);
    setFailed(!ok);
    setBusy(false);
  }

  return (
    <main className="signin">
      <section className="card signin-card">
        <div className="brand signin-brand">
          <span className="brand-mark" aria-hidden="true">⚗</span>
          <span className="brand-copy">
            <strong className="brand-alan">Alan</strong>
            <small className="brand-by">by Alchemist</small>
          </span>
        </div>
        <h1>{t("signInTitle")}</h1>
        <p className="muted">{t("signInDetail")}</p>
        <p className="signin-demo">
          Synthetic demo data only — no real student, parent or staff records.
        </p>
        <form className="form-stack" onSubmit={submit}>
          <label htmlFor="service-key">{t("serviceKey")}</label>
          <input
            id="service-key"
            type="password"
            autoComplete="off"
            required
            value={key}
            onChange={(event) => setKey(event.target.value)}
          />
          <small className="muted">{t("serviceKeyHint")}</small>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? "…" : t("signIn")}
          </button>
        </form>
        {failed ? (
          <p className="refusal" role="alert">
            {t("signInFailed")}
            {error instanceof ApiError ? ` (${error.status})` : ""}
          </p>
        ) : null}
      </section>
    </main>
  );
}
