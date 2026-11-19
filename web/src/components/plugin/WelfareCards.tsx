// Day 5 case cards: welfare convergence and data health.
//
// Both are read-only. They render what the API computed and nothing else: a
// case with no resolved clause is shown as uncited (the attendance notice
// stands), a blocker keeps its closed reason code, and a malformed row is
// dropped rather than drawn with a guessed number.

import { api } from "../../api/client";
import { formatAsOf, shortHash } from "../../lib/chat";
import { useAsync } from "../../lib/useAsync";
import {
  healthBlockerText,
  healthBlockers,
  healthSectionText,
  healthSections,
  healthSummary,
  isCited,
  sisText,
  welfareCases,
  welfareClauseText,
  welfareSignalText,
  welfareSummary,
  type DataHealth,
  type WelfareScan,
} from "../../lib/welfare";
import { useLocale } from "../LocaleProvider";

function WelfareBody({ scan }: { scan: WelfareScan | null }) {
  const { locale, t } = useLocale();
  const cases = welfareCases(scan);
  if (cases.length === 0) {
    return <p className="muted">{welfareSummary(scan, locale)}</p>;
  }
  return (
    <>
      <p className="muted">{welfareSummary(scan, locale)}</p>
      <ul className="alan-case-list" aria-label={t("welfareCasesAria")}>
        {cases.map((item) => {
          const cited = isCited(item);
          return (
            <li
              key={item.case_ref}
              className="alan-case"
              data-testid="alan-welfare-case"
            >
              <div className="alan-case-head">
                <span className="alan-case-title">
                  {item.student_name || t("studentLabel", { id: item.student_id })}
                  {" · "}
                  {t("gradeShort", { grade: item.grade_level })}
                </span>
                <span
                  className={`badge ${cited ? "badge-critical" : "badge-warning"}`}
                >
                  {cited ? t("welfareCancelled") : t("uncited")}
                </span>
              </div>
              <span className="alan-case-detail">
                {welfareSignalText(item.signals, locale)}
              </span>
              {cited ? (
                <span className="alan-case-meta">
                  {welfareClauseText(item.policy, locale)}
                  {item.policy?.policy_pack_version
                    ? ` · ${t("packLabel", {
                        pack: shortHash(item.policy.policy_pack_version),
                      })}`
                    : ""}
                </span>
              ) : (
                <span className="alan-case-meta">{t("welfareUncited")}</span>
              )}
              {item.as_of ? (
                <span className="alan-case-meta">
                  {t("asOf", { as_of: formatAsOf(item.as_of) })}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
      <p className="muted">{t("welfareAction")}</p>
    </>
  );
}

export function WelfareCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.welfareCases(), []);
  return (
    <article
      className="card alan-card alan-welfare"
      data-testid="alan-welfare"
      aria-labelledby="alan-welfare-title"
    >
      <h2 id="alan-welfare-title">{t("welfareTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("welfareLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("welfareUnavailable")}</p>
      ) : (
        <WelfareBody scan={state.data} />
      )}
    </article>
  );
}

function DataHealthBody({ health }: { health: DataHealth | null }) {
  const { locale, t } = useLocale();
  const blockers = healthBlockers(health);
  const sections = healthSections(health);
  return (
    <>
      <p className="muted">{healthSummary(health, locale)}</p>
      {blockers.length > 0 ? (
        <ul className="alan-case-list" aria-label={t("dataHealthBlockersAria")}>
          {blockers.map((blocker, index) => (
            <li
              key={`${blocker.reason_code}-${blocker.grade_level ?? index}`}
              className="alan-case"
              data-testid="alan-data-health-blocker"
            >
              <span className="alan-case-detail">
                {healthBlockerText(blocker, locale)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {sections.length > 0 ? (
        <ul className="alan-health-sections" aria-label={t("dataHealthSectionsAria")}>
          {sections.map((section) => (
            <li key={section.grade_level}>
              <span
                className={`alan-dot ${section.status === "OK" ? "alan-dot-good" : "alan-dot-critical"}`}
                aria-hidden="true"
              />
              {healthSectionText(section, locale)}
            </li>
          ))}
        </ul>
      ) : null}
      <p className="muted">{sisText(health, locale)}</p>
      {health?.generated_at ? (
        <p className="muted">
          {t("asOf", { as_of: formatAsOf(health.generated_at) })}
        </p>
      ) : null}
    </>
  );
}

export function DataHealthCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.dataHealth(), []);
  return (
    <article
      className="card alan-card alan-data-health"
      data-testid="alan-data-health"
      aria-labelledby="alan-data-health-title"
    >
      <h2 id="alan-data-health-title">{t("dataHealthTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("dataHealthLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("dataHealthUnavailable")}</p>
      ) : (
        <DataHealthBody health={state.data} />
      )}
    </article>
  );
}
