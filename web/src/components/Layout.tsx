import { useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import {
  branding,
  navPermission,
  type MessageKey,
} from "../lib/branding";
import { isEmbed } from "../lib/format";
import { currentTheme, toggleTheme, type Theme } from "../lib/theme";
import { AlanMark } from "./AlanMark";
import { useLocale } from "./LocaleProvider";
import { useUiMode } from "./UiModeProvider";

interface NavItem {
  to: string;
  labelKey: MessageKey;
  end?: boolean;
}

interface NavGroup {
  id: string;
  labelKey: MessageKey;
  items: NavItem[];
}

/**
 * Four quiet groups instead of eighteen equal links. All groups start open so
 * a direct route is always one click away; a user can fold a group they are
 * not using. The links and permissions are unchanged.
 */
// Deep purge (2026-12-12): Alan-only sidebar. The standalone school-ops
// groups (work/trust pages) were removed with their pages; what remains
// is Alan's own surfaces plus its admin neighbours.
const NAV_GROUPS: NavGroup[] = [
  {
    id: "today",
    labelKey: "navToday",
    items: [
      { to: "/plugin", labelKey: "plugin" },
      { to: "/chat", labelKey: "chat" },
      { to: "/operations", labelKey: "operations" },
      { to: "/approvals", labelKey: "approvals" },
    ],
  },
  {
    id: "work",
    labelKey: "navWork",
    items: [
      { to: "/artifacts", labelKey: "artifacts" },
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

export function Layout() {
  const location = useLocation();
  const { user, signOut } = useAuth();
  const { t, toggleLocale } = useLocale();
  const { mode, toggle } = useUiMode();
  const embed = isEmbed(location.search);
  const [navOpen, setNavOpen] = useState(false);
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  const [theme, setTheme] = useState<Theme>(() => currentTheme());
  const isService = String(user?.user.role ?? "").toLowerCase() === "service";
  const displayName = isService
    ? "Principal"
    : (user?.user.name ?? user?.user.person_id ?? "");

  const groups = NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => {
      const permission = navPermission[item.to];
      return !permission || Boolean(user?.permissions.includes(permission));
    }),
  })).filter((group) => group.items.length > 0);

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
                <AlanMark size={28} />
              )}
            </span>
            <span className="brand-copy">
              <strong className="brand-alan">Veylora</strong>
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
            <button
              type="button"
              className="btn btn-ghost"
              aria-label={t("themeAria")}
              aria-pressed={theme === "dark"}
              title={t("themeAria")}
              onClick={() => setTheme(toggleTheme())}
            >
              {theme === "dark" ? t("themeDark") : t("themeLight")}
            </button>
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
          <Outlet />
        </main>
      </div>
    </div>
  );
}
