// ALAN-1 Day 16 — Teams cards: the staged message and the meeting brief.
//
// Both are read surfaces.  The staged card says "Nothing sent yet" and links to
// the approvals page; the brief shows calendar evidence, the related pending
// approvals and an explicit blocked reason when the calendar cannot be read.
// Neither card joins a meeting, records audio or renders a transcript, and
// neither can send.

import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  briefBlocked,
  briefBlockedReason,
  briefDay,
  briefEvents,
  briefIsReadOnly,
  relatedApprovalCount,
  stagedRows,
} from "../../lib/teams";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { ErrorState, StatusBadge } from "../Ui";

export function TeamsStagedCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.teamsStaged(), []);
  const data = state.data;
  const items = stagedRows(data);

  return (
    <article
      className="card alan-card alan-teams-staged"
      data-testid="alan-teams-staged"
      aria-labelledby="alan-teams-staged-title"
    >
      <h2 id="alan-teams-staged-title">{t("teamsStagedTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("teamsLoading")}</p>
      ) : state.error ? (
        <ErrorState error={state.error} onRetry={() => {}} />
      ) : items.length === 0 ? (
        <p className="muted">{t("teamsStagedEmpty")}</p>
      ) : (
        <>
          <p>
            <strong>{t("teamsNothingSent")}</strong>
          </p>
          <ul className="alan-case-list" aria-label={t("teamsStagedAria")}>
            {items.map((item) => (
              <li
                key={item.approval_id}
                className="alan-case"
                data-testid="alan-teams-staged-item"
              >
                <div className="alan-case-head">
                  <span className="alan-case-title">
                    {item.channel_name || t("teamsChannelFallback")}
                  </span>
                  <StatusBadge
                    tone={item.status === "PENDING_HUMAN_APPROVAL"
                      ? "warning"
                      : "neutral"}
                  >
                    {item.status === "PENDING_HUMAN_APPROVAL"
                      ? t("teamsAwaitingApproval")
                      : item.status}
                  </StatusBadge>
                </div>
                <p className="alan-digest-preview">{item.body_preview}</p>
                <span className="alan-case-meta">{item.approval_id}</span>
              </li>
            ))}
          </ul>
          <p className="muted">{t("teamsStagedDetail")}</p>
          <Link className="btn btn-ghost" to="/approvals">
            {t("whatsappOpenApprovals")}
          </Link>
        </>
      )}
    </article>
  );
}

export function TeamsBriefCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.teamsBrief(), []);
  const data = state.data;
  const events = briefEvents(data);
  const readOnly = briefIsReadOnly(data);

  return (
    <article
      className="card alan-card alan-teams-brief"
      data-testid="alan-teams-brief"
      aria-labelledby="alan-teams-brief-title"
    >
      <h2 id="alan-teams-brief-title">{t("teamsBriefTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("teamsLoading")}</p>
      ) : state.error || !data ? (
        <p className="muted">{t("teamsUnavailable")}</p>
      ) : (
        <>
          <p className="muted">
            {t("teamsBriefDay", { day: briefDay(data) })}
            {data.as_of
              ? ` · ${t("asOf", { as_of: formatAsOf(data.as_of) })}`
              : ""}
          </p>
          {briefBlocked(data) ? (
            <p className="muted" data-testid="alan-teams-brief-blocked">
              {t("teamsBriefBlocked", { reason: briefBlockedReason(data) })}
            </p>
          ) : events.length === 0 ? (
            <p className="muted">{t("teamsBriefEmpty")}</p>
          ) : (
            <ul className="alan-brief-lines" aria-label={t("teamsBriefAria")}>
              {events.map((event) => (
                <li
                  key={event.external_id}
                  className="alan-brief-line"
                  data-testid="alan-teams-brief-event"
                >
                  <span className="alan-brief-line-label">{event.summary}</span>
                  <span className="alan-brief-line-source">
                    {formatAsOf(event.occurred_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="muted">
            {t("teamsBriefRelated", {
              count: relatedApprovalCount(data),
            })}
          </p>
          <p className="muted">
            {readOnly ? t("teamsBriefReadOnly") : t("teamsUnavailable")}
          </p>
        </>
      )}
    </article>
  );
}
