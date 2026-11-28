// Day 7 cards: grading moderation counts and the M8 portal co-sign matrix.
//
// Both are read-only. Alan cannot moderate, publish, fill or submit: there is
// no button and no link on either card. A malformed row is dropped by the
// formatter rather than rendered with a guessed number, and each card shows
// its as-of and its evidence source.

import { api } from "../../api/client";
import { formatAsOf, shortHash } from "../../lib/chat";
import { useAsync } from "../../lib/useAsync";
import {
  anomalyRows,
  moderationEvidenceText,
  moderationNextAction,
  queueRows,
  refusalRows,
  twoKeyRule,
  type ModerationSummary,
} from "../../lib/moderation";
import {
  cosignEvidenceText,
  cosignRefusalDetail,
  cosignRows,
  cosignSummary,
  cosignTargetText,
  type CosignReadiness,
} from "../../lib/cosign";
import { useLocale } from "../LocaleProvider";
import { Token } from "../Ui";

function ModerationBody({ summary }: { summary: ModerationSummary | null }) {
  const { locale, t } = useLocale();
  const rows = queueRows(summary, locale);
  const anomalies = anomalyRows(summary);
  const refusals = refusalRows(summary);
  const evidence = moderationEvidenceText(summary, locale);
  return (
    <>
      <p className="muted">
        {t("asOf", {
          as_of: summary
            ? formatAsOf(summary.as_of)
            : t("unknownTime"),
        })}
      </p>
      <p>{moderationNextAction(summary, locale)}</p>

      {rows.length > 0 ? (
        <ul
          className="alan-stage-list"
          aria-label={t("moderationQueueAria")}
          data-testid="alan-moderation-queue"
        >
          {rows.map((row) => (
            <li key={row.key} data-testid="alan-moderation-queue-row">
              <span>{row.label}</span>
              <span className="alan-brief-line-value">{row.count}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">{t("moderationUnavailable")}</p>
      )}

      {anomalies.length > 0 ? (
        <ul className="alan-stage-list" aria-label={t("moderationAnomaliesAria")}>
          {anomalies.map((item) => (
            <li key={item.code}>
              <span>{item.code}</span>
              <span className="alan-brief-line-value">{item.count}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {refusals.map((item) => (
        <p className="muted" key={item.code} data-testid="alan-moderation-refusal">
          <strong>{item.code}</strong> · {item.count} — {item.reason}
        </p>
      ))}

      <p className="muted">{twoKeyRule(summary, locale)}</p>
      {evidence ? <p className="muted">{evidence}</p> : null}
      {summary?.policy_pack_version ? (
        <p className="muted">
          {t("packLabel", { pack: shortHash(summary.policy_pack_version) })}
        </p>
      ) : null}
    </>
  );
}

export function GradingModerationCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.chatGradingModeration(), []);
  return (
    <article
      className="card alan-card alan-grading-moderation"
      data-testid="alan-grading-moderation"
      aria-labelledby="alan-grading-moderation-title"
    >
      <h2 id="alan-grading-moderation-title">{t("moderationTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("moderationLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("moderationUnavailable")}</p>
      ) : (
        <ModerationBody summary={state.data} />
      )}
    </article>
  );
}

function CosignBody({ readiness }: { readiness: CosignReadiness | null }) {
  const { locale, t } = useLocale();
  const rows = cosignRows(readiness);
  const refused = readiness?.status === "REFUSED";
  return (
    <>
      <p className="muted">
        {t("asOf", {
          as_of: readiness
            ? formatAsOf(readiness.as_of)
            : t("unknownTime"),
        })}
      </p>
      <div className="alan-case-head">
        <span className={`badge ${refused ? "badge-critical" : "badge-good"}`}>
          {refused ? t("cosignRefused") : t("cosignVerified")}
        </span>
        <span className="alan-case-meta">
          {cosignTargetText(readiness, locale)}
        </span>
      </div>
      <p data-testid="alan-portal-cosign-summary">
        {cosignSummary(readiness, locale)}
      </p>
      {refused ? (
        <p className="muted">{cosignRefusalDetail(readiness)}</p>
      ) : null}

      {rows.length > 0 ? (
        <ul className="alan-matrix-list" aria-label={t("cosignFieldsAria")}>
          {rows.map((row) => (
            <li
              className="alan-matrix-row"
              data-testid="alan-portal-cosign-row"
              key={row.field}
            >
              <span className="alan-matrix-field">{row.field}</span>
              <Token label="portal selector">{row.selector}</Token>
              <span
                className={`badge ${
                  row.status === "VERIFIED" ? "badge-good" : "badge-warning"
                }`}
              >
                {row.status}
              </span>
              {row.value_sha256 ? (
                <span className="alan-matrix-meta">
                  {row.value_sha256.slice(0, 12)}…
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">{t("cosignUnavailable")}</p>
      )}

      <p className="muted">{cosignEvidenceText(readiness, locale)}</p>
      <p className="muted">{t("cosignReadOnly")}</p>
    </>
  );
}

export function PortalCosignCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.chatSinkerReadiness(), []);
  return (
    <article
      className="card alan-card alan-portal-cosign"
      data-testid="alan-portal-cosign"
      aria-labelledby="alan-portal-cosign-title"
    >
      <h2 id="alan-portal-cosign-title">{t("cosignTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("cosignLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("cosignUnavailable")}</p>
      ) : (
        <CosignBody readiness={state.data} />
      )}
    </article>
  );
}
