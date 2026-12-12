import { useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { signInErrorMessage, useAuth } from "../auth/AuthContext";
import { api } from "../api/client";
import {
  branding,
  canAccess,
  navAccess,
  type AccessSubject,
  type MessageKey,
} from "../lib/branding";
import { isEmbed } from "../lib/format";
import { useLocale } from "./LocaleProvider";
import { useUiMode } from "./UiModeProvider";

export interface NavItem {
  to: string;
  labelKey: MessageKey;
  end?: boolean;
}

export interface NavGroup {
  id: string;
  labelKey: MessageKey;
  items: NavItem[];
}

/**
 * Four quiet groups instead of eighteen equal links. All groups start open so
 * a direct route is always one click away; a user can fold a group they are
 * not using. Each link is filtered by the scope gate in `navAccess`; when the
 * backend has not shipped scopes yet, that gate falls back to the legacy flat
 * permission inside `canAccess`.
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    id: "today",
    labelKey: "navToday",
    items: [
      { to: "/plugin", labelKey: "plugin" },
      { to: "/chat", labelKey: "chat" },
    ],
  },
  {
    id: "work",
    labelKey: "navWork",
    items: [
      { to: "/", labelKey: "dashboard", end: true },
      { to: "/register", labelKey: "register" },
      { to: "/attendance", labelKey: "attendance" },
      { to: "/clinic", labelKey: "clinic" },
      { to: "/compliance", labelKey: "compliance" },
      { to: "/grading", labelKey: "grading" },
      { to: "/markbook", labelKey: "markbook" },
      { to: "/curriculum", labelKey: "curriculum" },
      { to: "/substitutes", labelKey: "substitutes" },
      { to: "/artifacts", labelKey: "artifacts" },
    ],
  },
  {
    id: "trust",
    labelKey: "navTrust",
    items: [
      { to: "/approvals", labelKey: "approvals" },
      { to: "/audit", labelKey: "audit" },
      { to: "/graph", labelKey: "graph" },
    ],
  },
  {
    id: "settings",
    labelKey: "navSettings",
    items: [
      { to: "/templates", labelKey: "templates" },
      { to: "/connectors", labelKey: "connectors" },
    ],
  },
];

/**
 * The visible navigation for a `/me` subject. Pure so the role-house matrix
 * can be tested without a browser or a live backend.
 */
export function visibleNavGroups(
  subject: AccessSubject | null | undefined,
): NavGroup[] {
  return NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => canAccess(subject, navAccess[item.to])),
  })).filter((group) => group.items.length > 0);
}

/**
 * Change the password, then refresh `/me` so `must_change_password` clears.
 * Extracted so the ordering is testable without a DOM. Throws on failure;
 * the caller shows the server's plain-English error and the card stays.
 */
export async function submitPasswordChange(
  changePassword: (input: {
    current_password: string;
    new_password: string;
  }) => Promise<unknown>,
  refreshMe: () => Promise<unknown>,
  input: { current_password: string; new_password: string },
): Promise<boolean> {
  if (!input.current_password || !input.new_password) return false;
  await changePassword(input);
  await refreshMe();
  return true;
}

/**
 * Shown after a password sign-in with a temporary password. There is no
 * dismiss control: the card goes away only when `/me` says the password no
 * longer needs changing.
 */
export function MustChangePasswordCard() {
  const { mustChangePassword, refreshMe } = useAuth();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (!mustChangePassword) return null;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      await submitPasswordChange(
        (input) => api.changePassword(input),
        refreshMe,
        { current_password: currentPassword, new_password: newPassword },
      );
      setCurrentPassword("");
      setNewPassword("");
    } catch (caught) {
      setProblem(
        signInErrorMessage(caught) ??
          "Your password could not be changed. Check your current password and try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="change-password-title">
      <h2 id="change-password-title">Change your password</h2>
      <p className="muted">
        You signed in with a temporary password. Choose a new one to continue —
        use at least 10 characters.
      </p>
      <form className="form-stack" onSubmit={submit}>
        <label htmlFor="current-password">Current password</label>
        <input
          id="current-password"
          type="password"
          autoComplete="current-password"
          required
          value={currentPassword}
          onChange={(event) => setCurrentPassword(event.target.value)}
        />
        <label htmlFor="new-password">New password</label>
        <input
          id="new-password"
          type="password"
          autoComplete="new-password"
          required
          value={newPassword}
          onChange={(event) => setNewPassword(event.target.value)}
        />
        <small className="muted">At least 10 characters.</small>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "…" : "Change password"}
        </button>
      </form>
      {problem ? (
        <p className="refusal" role="alert">
          {problem}
        </p>
      ) : null}
    </section>
  );
}

export function Layout() {
  const location = useLocation();
  const { user, signOut } = useAuth();
  const { t, toggleLocale } = useLocale();
  const { mode, toggle } = useUiMode();
  const embed = isEmbed(location.search);
  const [navOpen, setNavOpen] = useState(false);
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  const isService = String(user?.user.role ?? "").toLowerCase() === "service";
  const displayName = isService
    ? "Principal"
    : (user?.user.name ?? user?.user.person_id ?? "");

  const groups = visibleNavGroups(user);

  function toggleGroup(id: string) {
    setFolded((current) => ({ ...current, [id]: !current[id] }));
  }

  return (
    <div
      className={`shell${embed ? " shell-embed" : ""}${navOpen ? " shell-nav-open" : ""}`}
      data-ui-mode={mode}
    >
      <a className="skip-link" href="#main">
        {t("skipToContent")}
      </a>
      {!embed ? (
        <aside className="sidebar" aria-label={t("primaryNavigation")}>
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              {branding.logoUrl ? (
                <img src={branding.logoUrl} alt="" width={24} height={24} />
              ) : (
                "⚗"
              )}
            </span>
            <span className="brand-copy">
              <strong className="brand-alan">Alan</strong>
              <small className="brand-by">by Alchemist</small>
            </span>
          </div>
          <nav aria-label={t("schoolNavigation")}>
            {groups.map((group) => {
              const open = !folded[group.id];
              return (
                <section className="nav-group" key={group.id}>
                  <button
                    type="button"
                    className="nav-group-title"
                    aria-expanded={open}
                    onClick={() => toggleGroup(group.id)}
                  >
                    <span>{t(group.labelKey)}</span>
                    <span className="nav-group-count">{group.items.length}</span>
                  </button>
                  {open ? (
                    <div className="nav-group-links">
                      {group.items.map((item) => (
                        <NavLink
                          key={item.to}
                          to={item.to}
                          end={item.end}
                          onClick={() => setNavOpen(false)}
                          className={({ isActive }) =>
                            isActive ? "nav-link active" : "nav-link"
                          }
                        >
                          {t(item.labelKey)}
                        </NavLink>
                      ))}
                    </div>
                  ) : null}
                </section>
              );
            })}
          </nav>
          <div className="sidebar-footer">
            <small>{t("signedInAs")}</small>
            <strong>{displayName}</strong>
            <small>
              {isService ? "Principal" : user?.user.role} · {user?.user.school_id}
            </small>
            <button type="button" className="btn btn-ghost" onClick={toggleLocale}>
              {t("language")}
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => void signOut()}>
              {t("signOut")}
            </button>
          </div>
        </aside>
      ) : null}
      <div className="content">
        {!embed ? (
          <header className="topbar">
            <button
              type="button"
              className="btn btn-ghost nav-toggle"
              aria-label={navOpen ? t("navClose") : t("navOpen")}
              onClick={() => setNavOpen((open) => !open)}
            >
              {navOpen ? t("navClose") : t("navOpen")}
            </button>
            <span className="topbar-wordmark" aria-label="Alan by Alchemist">
              <span className="wordmark-alan">Alan</span>
              <span className="wordmark-sub">
                <span className="wordmark-by">by</span>
                <span className="wordmark-house">Alchemist</span>
              </span>
            </span>
            <span
              className="topbar-demo-badge"
              title="This prototype uses synthetic school data only."
            >
              Synthetic demo
            </span>
            <div className="topbar-actions">
              <button
                type="button"
                className="ui-mode-toggle"
                data-testid="ui-mode-toggle"
                aria-pressed={mode === "expert"}
                aria-label={t("uiModeAria")}
                title={t("uiModeHelp")}
                onClick={toggle}
              >
                <span className={mode === "simple" ? "is-active" : ""}>
                  {t("uiSimple")}
                </span>
                <span className={mode === "expert" ? "is-active" : ""}>
                  {t("uiExpert")}
                </span>
              </button>
              <span className="topbar-note">{t("approvalNote")}</span>
            </div>
          </header>
        ) : null}
        <main id="main" className="main">
          <MustChangePasswordCard />
          <Outlet />
        </main>
      </div>
    </div>
  );
}
