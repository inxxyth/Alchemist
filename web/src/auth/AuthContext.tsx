import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, api, clearSession } from "../api/client";
import type { MeResponse } from "../api/types";
import { AlanMark } from "../components/AlanMark";
import { branding, translate } from "../lib/branding";

interface AuthContextValue {
  user: MeResponse | null;
  loading: boolean;
  error: unknown;
  signInWithKey: (key: string) => Promise<boolean>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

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

  useEffect(() => {
    const expire = () => {
      bootstrapPromise = null;
      clearSession();
      setUser(null);
    };
    window.addEventListener("msoe:auth-expired", expire);
    return () => window.removeEventListener("msoe:auth-expired", expire);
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

  return (
    <AuthContext.Provider value={{ user, loading, error, signInWithKey, signOut }}>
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
  children,
}: {
  permission: string;
  children: ReactNode;
}) {
  const { user } = useAuth();
  const allowed = Boolean(user?.permissions.includes(permission));
  if (allowed) return <>{children}</>;
  return (
    <section className="card access-denied">
      <h1>{translate(branding.defaultLocale, "accessDenied")}</h1>
      <p className="muted">{translate(branding.defaultLocale, "accessDeniedDetail")}</p>
    </section>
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
          <span className="brand-mark" aria-hidden="true"><AlanMark size={28} /></span>
          <span className="brand-copy">
            <strong className="brand-alan">Veylora</strong>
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
