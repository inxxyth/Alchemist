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
  WELFARE_CANCELLED,
  WELFARE_UNCITED,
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

function WelfareBody({ scan }: { scan: WelfareScan | null }) {
  const cases = welfareCases(scan);
  if (cases.length === 0) {
    return <p className="muted">{welfareSummary(scan)}</p>;
  }
  return (
    <>
      <p className="muted">{welfareSummary(scan)}</p>
      <ul className="alan-case-list" aria-label="Welfare convergence cases">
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
                  {item.student_name || `Student ${item.student_id}`} · Grade{" "}
                  {item.grade_level}
                </span>
                <span
                  className={`badge ${cited ? "badge-critical" : "badge-warning"}`}
                >
                  {cited ? WELFARE_CANCELLED : "Uncited"}
                </span>
              </div>
              <span className="alan-case-detail">
                {welfareSignalText(item.signals)}
              </span>
              {cited ? (
                <span className="alan-case-meta">
                  {welfareClauseText(item.policy)}
                  {item.policy?.policy_pack_version
                    ? ` · pack ${shortHash(item.policy.policy_pack_version)}`
                    : ""}
                </span>
              ) : (
                <span className="alan-case-meta">{WELFARE_UNCITED}</span>
              )}
              {item.as_of ? (
                <span className="alan-case-meta">
                  as of {formatAsOf(item.as_of)}
                </span>
              ) : null}
            </li>
          );
        })}
      </ul>
      <p className="muted">
        A case proposes an intervention; nothing is staged, sent or approved
        here.
      </p>
    </>
  );
}

export function WelfareCard() {
  const state = useAsync(() => api.welfareCases(), []);
  return (
    <article
      className="card alan-card alan-welfare"
      data-testid="alan-welfare"
      aria-labelledby="alan-welfare-title"
    >
      <h2 id="alan-welfare-title">Welfare convergence · last 14 days</h2>
      {state.loading ? (
        <p className="muted">Loading the welfare scan…</p>
      ) : state.error ? (
        <p className="muted">The welfare scan is unavailable.</p>
      ) : (
        <WelfareBody scan={state.data} />
      )}
    </article>
  );
}

function DataHealthBody({ health }: { health: DataHealth | null }) {
  const blockers = healthBlockers(health);
  const sections = healthSections(health);
  return (
    <>
      <p className="muted">{healthSummary(health)}</p>
      {blockers.length > 0 ? (
        <ul className="alan-case-list" aria-label="Data health blockers">
          {blockers.map((blocker, index) => (
            <li
              key={`${blocker.reason_code}-${blocker.grade_level ?? index}`}
              className="alan-case"
              data-testid="alan-data-health-blocker"
            >
              <span className="alan-case-detail">
                {healthBlockerText(blocker)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {sections.length > 0 ? (
        <ul className="alan-health-sections" aria-label="Register completeness">
          {sections.map((section) => (
            <li key={section.grade_level}>
              <span
                className={`alan-dot ${section.status === "OK" ? "alan-dot-good" : "alan-dot-critical"}`}
                aria-hidden="true"
              />
              {healthSectionText(section)}
            </li>
          ))}
        </ul>
      ) : null}
      <p className="muted">{sisText(health)}</p>
      {health?.generated_at ? (
        <p className="muted">as of {formatAsOf(health.generated_at)}</p>
      ) : null}
    </>
  );
}

export function DataHealthCard() {
  const state = useAsync(() => api.dataHealth(), []);
  return (
    <article
      className="card alan-card alan-data-health"
      data-testid="alan-data-health"
      aria-labelledby="alan-data-health-title"
    >
      <h2 id="alan-data-health-title">Data health · registers and SIS</h2>
      {state.loading ? (
        <p className="muted">Loading the data-health check…</p>
      ) : state.error ? (
        <p className="muted">The data-health check is unavailable.</p>
      ) : (
        <DataHealthBody health={state.data} />
      )}
    </article>
  );
}
