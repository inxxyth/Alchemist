// A denial is still an answer (AGENTS.md rule 10): say what could not be
// opened, which `domain:action` key is missing, and what the person can do
// next. It is rendered for every direct URL whose scope the role does not
// hold, so a hidden link never becomes a blank screen or a crash.

import { Link } from "react-router-dom";
import { useLocale } from "./LocaleProvider";

export interface AccessDeniedProps {
  /** The `domain:action` scope(s) the screen requires. */
  required: string[];
  role?: string;
  path?: string;
  homePath?: string | null;
  permVersion?: number | null;
}

export function AccessDenied({
  required,
  role,
  path,
  homePath,
  permVersion,
}: AccessDeniedProps) {
  const { t } = useLocale();
  const scope = required.length
    ? required.join(", ")
    : "a permission your role does not have";
  return (
    <section
      className="card access-denied"
      data-testid="access-denied"
      aria-labelledby="access-denied-title"
    >
      <h1 id="access-denied-title">{t("denialTitle")}</h1>
      <p>{t("denialWhat", { path: path ?? "this screen", scope })}</p>
      <p className="muted">{t("denialRole", { role: role ?? "unknown" })}</p>
      <p className="refusal">
        <strong>{t("denialMissing", { scope })}</strong>
      </p>
      <h2>{t("denialTry")}</h2>
      <ul>
        {homePath ? (
          <li>
            <Link className="btn btn-ghost" to={homePath}>
              {t("denialHome")}
            </Link>
          </li>
        ) : (
          <li>{t("denialNoHome")}</li>
        )}
        <li>{t("denialAsk", { scope })}</li>
      </ul>
      {typeof permVersion === "number" ? (
        <p className="muted">{t("denialVersion", { version: permVersion })}</p>
      ) : null}
    </section>
  );
}
