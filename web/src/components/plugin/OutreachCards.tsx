// Day 6 cards: the family anti-fatigue shield and the attendance outreach
// counts. Both are read-only previews: staging and sending stay behind the
// human approval path, so neither card offers a button.

import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import { useAsync } from "../../lib/useAsync";
import {
  curfewText,
  familyDigests,
  outreachText,
  redactionText,
  reductionText,
  stageRows,
  type FamilyShield,
  type OutreachSummary,
} from "../../lib/shield";
import { useLocale } from "../LocaleProvider";

function ShieldBody({ shield }: { shield: FamilyShield | null }) {
  const { locale, t } = useLocale();
  const digests = familyDigests(shield);
  if (digests.length === 0) {
    return <p className="muted">{t("shieldEmpty")}</p>;
  }
  return (
    <>
      <p className="muted">{reductionText(shield?.counts, locale)}</p>
      <ul className="alan-case-list" aria-label={t("familyDigestsAria")}>
        {digests.map((item) => (
          <li
            key={item.family_id}
            className="alan-case"
            data-testid="alan-family-digest"
          >
            <div className="alan-case-head">
              <span className="alan-case-title">
                {item.subject || t("familyLabel", { id: item.family_id })}
              </span>
              <span
                className={`badge ${item.allowed_now === false ? "badge-warning" : "badge-good"}`}
              >
                {curfewText(item, locale)}
              </span>
            </div>
            <span className="alan-case-detail">
              {item.raw_count} alert{item.raw_count === 1 ? "" : "s"} →{" "}
              {item.digest_count} digest
              {item.sibling_count
                ? ` · ${item.sibling_count} sibling${item.sibling_count === 1 ? "" : "s"}`
                : ""}
            </span>
            <span className="alan-case-meta">{redactionText(item, locale)}</span>
            {item.preview ? (
              <p className="alan-digest-preview">{item.preview}</p>
            ) : null}
            {item.as_of ? (
              <span className="alan-case-meta">
                {t("asOf", { as_of: formatAsOf(item.as_of) })}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
      <p className="muted">{t("familyAction")}</p>
    </>
  );
}

export function FamilyShieldCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.familyDigests(), []);
  return (
    <article
      className="card alan-card alan-family-shield"
      data-testid="alan-family-shield"
      aria-labelledby="alan-family-shield-title"
    >
      <h2 id="alan-family-shield-title">{t("familyShieldTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("familyLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("familyUnavailable")}</p>
      ) : (
        <ShieldBody shield={state.data} />
      )}
    </article>
  );
}

function OutreachBody({ summary }: { summary: OutreachSummary | null }) {
  const { locale, t } = useLocale();
  const rows = stageRows(summary);
  return (
    <>
      <p className="muted">{outreachText(summary, locale)}</p>
      {rows.length > 0 ? (
        <ul className="alan-stage-list" aria-label={t("outreachStagesAria")}>
          {rows.map((row) => (
            <li key={row.label}>
              <span>{row.label}</span>
              <span className="alan-brief-line-value">{row.count}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {summary?.as_of ? (
        <p className="muted">
          {t("asOf", { as_of: formatAsOf(summary.as_of) })}
        </p>
      ) : null}
    </>
  );
}

export function AttendanceOutreachCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.chatAttendanceOutreach(), []);
  return (
    <article
      className="card alan-card alan-attendance-outreach"
      data-testid="alan-attendance-outreach"
      aria-labelledby="alan-attendance-outreach-title"
    >
      <h2 id="alan-attendance-outreach-title">{t("outreachTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("outreachLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("outreachUnavailable")}</p>
      ) : (
        <OutreachBody summary={state.data} />
      )}
    </article>
  );
}
