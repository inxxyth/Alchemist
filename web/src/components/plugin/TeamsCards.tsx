// ALAN-1 Day 16 + 17 — Teams cards: staged message, meeting brief, notes.
//
// All three are read surfaces.  The staged card says "Nothing sent yet" and
// links to the approvals page.  The brief cites calendar **and** channel
// evidence, each with its own status and as-of.  The notes card parses a
// transcript the organiser pastes: it returns proposals, never assignments,
// stores nothing and sends nothing.  No card joins a meeting or records audio.

import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  briefBlocked,
  briefBlockedReason,
  briefDay,
  briefEvidence,
  briefEvents,
  briefIsReadOnly,
  channelContextBlocked,
  channelContextItems,
  channelContextReason,
  evidenceLabel,
  evidenceOk,
  notesEmpty,
  notesRedactions,
  proposalLabel,
  proposalRows,
  relatedApprovalCount,
  stagedRows,
  suggestedFollowup,
  transcriptStored,
} from "../../lib/teams";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { StatusBadge } from "../Ui";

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
        <p className="muted">{t("teamsUnavailable")}</p>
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
  const { locale, t } = useLocale();
  const state = useAsync(() => api.teamsBrief(), []);
  const data = state.data;
  const events = briefEvents(data);
  const evidence = briefEvidence(data);
  const context = data?.channel_context;
  const contextItems = channelContextItems(context);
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

          {/* Day 17: the brief cites both sources, each with its own state. */}
          {evidence.length > 0 ? (
            <ul
              className="alan-legend"
              aria-label={t("teamsEvidenceAria")}
              data-testid="alan-teams-evidence"
            >
              {evidence.map((row) => (
                <li key={row.kind} data-testid="alan-teams-evidence-row">
                  <StatusBadge tone={evidenceOk(row) ? "good" : "warning"}>
                    {evidenceLabel(row.kind, locale)}
                  </StatusBadge>{" "}
                  {row.count}
                  {row.as_of
                    ? ` · ${t("asOf", { as_of: formatAsOf(row.as_of) })}`
                    : row.source
                      ? ` · ${row.source}`
                      : ""}
                </li>
              ))}
            </ul>
          ) : null}

          <div data-testid="alan-teams-channel-context">
            <h3>{t("teamsChannelContextTitle")}</h3>
            {channelContextBlocked(context) ? (
              <p className="muted">
                {t("teamsChannelContextBlocked", {
                  reason: channelContextReason(context),
                })}
              </p>
            ) : contextItems.length === 0 ? (
              <p className="muted">{t("teamsChannelContextEmpty")}</p>
            ) : (
              <ul className="alan-inbox-list">
                {contextItems.map((item) => (
                  <li
                    key={item.external_id}
                    className="alan-inbox-item"
                    data-testid="alan-teams-channel-item"
                  >
                    <span className="alan-inbox-summary">{item.summary}</span>
                    <span className="alan-case-meta">
                      {formatAsOf(item.occurred_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>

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

export function TeamsNotesCard() {
  const { locale, t } = useLocale();
  const [transcript, setTranscript] = useState("");
  const [nonce, setNonce] = useState(0);
  const [submitted, setSubmitted] = useState("");
  const state = useAsync(
    () => (submitted ? api.teamsNotesPreview(submitted) : Promise.resolve(null)),
    [nonce, submitted],
  );
  const data = state.data;
  const proposals = proposalRows(data);
  const followup = suggestedFollowup(data);

  return (
    <article
      className="card alan-card alan-teams-notes"
      data-testid="alan-teams-notes"
      aria-labelledby="alan-teams-notes-title"
    >
      <h2 id="alan-teams-notes-title">{t("teamsNotesTitle")}</h2>
      <p className="muted">{t("teamsNotesHelp")}</p>

      <form
        className="alan-notes-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!transcript.trim()) return;
          setSubmitted(transcript);
          setNonce((value) => value + 1);
        }}
      >
        <label className="muted" htmlFor="alan-teams-transcript">
          {t("teamsNotesPlaceholder")}
        </label>
        <textarea
          id="alan-teams-transcript"
          data-testid="alan-teams-transcript"
          value={transcript}
          onChange={(event) => setTranscript(event.target.value)}
          rows={4}
          aria-label={t("teamsNotesPlaceholder")}
        />
        {/* Read the transcript: a parse, not a send, an approval or an assign. */}
        <button className="btn btn-ghost" type="submit">
          {t("teamsNotesParse")}
        </button>
      </form>

      {state.loading ? (
        <p className="muted">{t("teamsLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("teamsUnavailable")}</p>
      ) : data === null || data === undefined ? null : notesEmpty(data) ? (
        <p className="muted" data-testid="alan-teams-notes-empty">
          {t("teamsNotesEmpty")}
        </p>
      ) : (
        <>
          <p className="muted" data-testid="alan-teams-notes-count">
            {t("teamsNotesCount", {
              count: data.proposal_count ?? proposals.length,
              actions: data.action_count ?? 0,
              decisions: data.decision_count ?? 0,
            })}
            {notesRedactions(data) > 0
              ? ` · ${t("redactions", { count: notesRedactions(data) })}`
              : ""}
          </p>
          <ul className="alan-case-list" aria-label={t("teamsNotesAria")}>
            {proposals.map((proposal) => (
              <li
                key={`${proposal.source}-${proposal.text.slice(0, 12)}`}
                className="alan-case"
                data-testid="alan-teams-proposal"
              >
                <div className="alan-case-head">
                  <span className="alan-case-title">
                    {proposalLabel(proposal.kind, locale)}
                  </span>
                  <span className="alan-case-meta">{proposal.source}</span>
                </div>
                <p className="alan-digest-preview">{proposal.text}</p>
                {proposal.owner_hint ? (
                  <span className="alan-case-meta">
                    {t("teamsNotesOwnerHint", { owner: proposal.owner_hint })}
                  </span>
                ) : null}
                {proposal.due_hint ? (
                  <span className="alan-case-meta">
                    {t("teamsNotesDueHint", { due: proposal.due_hint })}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
          {followup ? (
            <>
              <h3>{t("teamsNotesSuggested")}</h3>
              <p className="alan-digest-preview" data-testid="alan-teams-followup">
                {followup}
              </p>
            </>
          ) : null}
        </>
      )}

      {transcriptStored(data) ? null : (
        <p className="muted">{t("teamsNotesPrivacy")}</p>
      )}
    </article>
  );
}
