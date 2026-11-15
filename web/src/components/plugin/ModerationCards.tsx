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
  MODERATION_UNAVAILABLE,
  anomalyRows,
  moderationEvidenceText,
  moderationNextAction,
  queueRows,
  refusalRows,
  twoKeyRule,
  type ModerationSummary,
} from "../../lib/moderation";
import {
  COSIGN_UNAVAILABLE,
  cosignEvidenceText,
  cosignRefusalDetail,
  cosignRows,
  cosignSummary,
  cosignTargetText,
  type CosignReadiness,
} from "../../lib/cosign";

function ModerationBody({ summary }: { summary: ModerationSummary | null }) {
  const rows = queueRows(summary);
  const anomalies = anomalyRows(summary);
  const refusals = refusalRows(summary);
  const evidence = moderationEvidenceText(summary);
  return (
    <>
      <p className="muted">
        As of {summary ? formatAsOf(summary.as_of) : "an unknown time"}
      </p>
      <p>{moderationNextAction(summary)}</p>

      {rows.length > 0 ? (
        <ul
          className="alan-stage-list"
          aria-label="Grading submissions by status"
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
        <p className="muted">{MODERATION_UNAVAILABLE}</p>
      )}

      {anomalies.length > 0 ? (
        <ul className="alan-stage-list" aria-label="Anomaly reasons by code">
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

      <p className="muted">{twoKeyRule(summary)}</p>
      {evidence ? <p className="muted">{evidence}</p> : null}
      {summary?.policy_pack_version ? (
        <p className="muted">
          pack {shortHash(summary.policy_pack_version)}
        </p>
      ) : null}
    </>
  );
}

export function GradingModerationCard() {
  const state = useAsync(() => api.chatGradingModeration(), []);
  return (
    <article
      className="card alan-card alan-grading-moderation"
      data-testid="alan-grading-moderation"
      aria-labelledby="alan-grading-moderation-title"
    >
      <h2 id="alan-grading-moderation-title">Grading moderation · two keys</h2>
      {state.loading ? (
        <p className="muted">Loading the grading queue…</p>
      ) : state.error ? (
        <p className="muted">{MODERATION_UNAVAILABLE}</p>
      ) : (
        <ModerationBody summary={state.data} />
      )}
    </article>
  );
}

function CosignBody({ readiness }: { readiness: CosignReadiness | null }) {
  const rows = cosignRows(readiness);
  const refused = readiness?.status === "REFUSED";
  return (
    <>
      <p className="muted">
        As of {readiness ? formatAsOf(readiness.as_of) : "an unknown time"}
      </p>
      <div className="alan-case-head">
        <span className={`badge ${refused ? "badge-critical" : "badge-good"}`}>
          {refused ? "Refused" : "Verified"}
        </span>
        <span className="alan-case-meta">{cosignTargetText(readiness)}</span>
      </div>
      <p data-testid="alan-portal-cosign-summary">
        {cosignSummary(readiness)}
      </p>
      {refused ? (
        <p className="muted">{cosignRefusalDetail(readiness)}</p>
      ) : null}

      {rows.length > 0 ? (
        <ul className="alan-matrix-list" aria-label="Portal fields">
          {rows.map((row) => (
            <li
              className="alan-matrix-row"
              data-testid="alan-portal-cosign-row"
              key={row.field}
            >
              <span className="alan-matrix-field">{row.field}</span>
              <code>{row.selector}</code>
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
        <p className="muted">{COSIGN_UNAVAILABLE}</p>
      )}

      <p className="muted">{cosignEvidenceText(readiness)}</p>
      <p className="muted">
        Read-only co-sign: no submit, no export pack and no credential is
        included.
      </p>
    </>
  );
}

export function PortalCosignCard() {
  const state = useAsync(() => api.chatSinkerReadiness(), []);
  return (
    <article
      className="card alan-card alan-portal-cosign"
      data-testid="alan-portal-cosign"
      aria-labelledby="alan-portal-cosign-title"
    >
      <h2 id="alan-portal-cosign-title">Portal co-sign · ADEK eSIS</h2>
      {state.loading ? (
        <p className="muted">Loading the portal readiness matrix…</p>
      ) : state.error ? (
        <p className="muted">{COSIGN_UNAVAILABLE}</p>
      ) : (
        <CosignBody readiness={state.data} />
      )}
    </article>
  );
}
