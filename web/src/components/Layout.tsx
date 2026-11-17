import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import {
  branding,
  navPermission,
  translate,
  type Locale,
  type MessageKey,
} from "../lib/branding";
import { isEmbed } from "../lib/format";

const NAV: { to: string; labelKey: MessageKey; end?: boolean }[] = [
  { to: "/plugin", labelKey: "plugin" },
  { to: "/chat", labelKey: "chat" },
  { to: "/artifacts", labelKey: "artifacts" },
  { to: "/", labelKey: "dashboard", end: true },
  { to: "/agent", labelKey: "agent" },
  { to: "/attendance", labelKey: "attendance" },
  { to: "/clinic", labelKey: "clinic" },
  { to: "/compliance", labelKey: "compliance" },
  { to: "/grading", labelKey: "grading" },
  { to: "/curriculum", labelKey: "curriculum" },
  { to: "/substitutes", labelKey: "substitutes" },
  { to: "/executive", labelKey: "executive" },
  { to: "/sinker", labelKey: "sinker" },
  { to: "/approvals", labelKey: "approvals" },
  { to: "/audit", labelKey: "audit" },
  { to: "/graph", labelKey: "graph" },
  { to: "/templates", labelKey: "templates" },
];

export function Layout() {
  const location = useLocation();
  const { user, signOut } = useAuth();
  const embed = isEmbed(location.search);
  const [locale, setLocale] = useState<Locale>(branding.defaultLocale);
  const t = (key: MessageKey) => translate(locale, key);

  useEffect(() => {
    document.documentElement.lang = locale;
    document.documentElement.dir = locale === "ar" ? "rtl" : "ltr";
  }, [locale]);

  const visible = NAV.filter((item) => {
    const permission = navPermission[item.to];
    return !permission || Boolean(user?.permissions.includes(permission));
  });

  function toggleLocale() {
    setLocale((current) => (current === "en" ? "ar" : "en"));
  }

  return (
    <div className={`shell${embed ? " shell-embed" : ""}`}>
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      {!embed ? (
        <aside className="sidebar" aria-label="Primary">
          <div className="brand">
            <span className="brand-mark" aria-hidden="true">
              {branding.logoUrl ? (
                <img src={branding.logoUrl} alt="" width={24} height={24} />
              ) : (
                branding.shortName.slice(0, 1)
              )}
            </span>
            <span>
              <strong>{branding.productName}</strong>
              <small>{branding.productTagline}</small>
            </span>
          </div>
          <nav>
            {visible.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
              >
                {t(item.labelKey)}
              </NavLink>
            ))}
          </nav>
          <div className="sidebar-footer">
            <small>{t("signedInAs")}</small>
            <strong>{user?.user.name ?? user?.user.person_id}</strong>
            <small>
              {user?.user.role} · {user?.user.school_id}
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
            <span className="topbar-title">{branding.productName}</span>
            <span className="topbar-note">{t("approvalNote")}</span>
          </header>
        ) : null}
        <main id="main" className="main">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
