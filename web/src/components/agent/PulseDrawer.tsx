// Pulse drawer: proactive event and reaction status without a dashboard.

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { approvalHref } from "../../lib/agent";
import { goalStatusLabel, type AgentPulse } from "../../lib/agentHome";
import { useLocale } from "../LocaleProvider";

export function PulseDrawer({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useLocale();
  const [pulse, setPulse] = useState<AgentPulse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    setError(null);
    api
      .agentPulse()
      .then((result) => {
        if (active) setPulse(result);
      })
      .catch((problem) => {
        if (active) setError(problem instanceof Error ? problem.message : String(problem));
      });
    return () => {
      active = false;
    };
  }, [open]);

  if (!open) return null;
  return (
    <div className="alan-drawer-backdrop" role="presentation" onClick={onClose}>
      <aside
        className="alan-drawer alan-pulse-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={t("agentPulse")}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="alan-drawer-head">
          <div>
            <h2>{t("agentPulse")}</h2>
            <p className="muted">
              {pulse ? `${pulse.count} event(s)` : t("agentReady")}
            </p>
          </div>
          <button type="button" className="alan-agent-icon-button" aria-label="Close" onClick={onClose}>
            ×
          </button>
        </header>
        {error ? <p className="alan-agent-error">{error}</p> : null}
        {!error && !pulse ? <p className="muted">Loading…</p> : null}
        {pulse && pulse.events.length === 0 ? (
          <p className="muted">No proactive events yet.</p>
        ) : null}
        <ul className="alan-pulse-list">
          {pulse?.events.map((event) => (
            <li key={event.event_id}>
              <span className={`alan-pulse-dot alan-pulse-${event.status.toLowerCase()}`} />
              <div>
                <strong>
                  {event.headline ?? event.event_type.replaceAll("_", " ")}
                </strong>
                {event.detail ? <p>{event.detail}</p> : null}
                <p className="muted">
                  {event.source} · {event.status}
                  {event.occurred_at ? ` · ${event.occurred_at}` : ""}
                </p>
                {event.goal_status ? (
                  <p className="alan-pulse-goal">
                    Goal: {goalStatusLabel(event.goal_status)}
                    {event.reaction?.waiting_reason
                      ? ` · ${event.reaction.waiting_reason}`
                      : ""}
                  </p>
                ) : null}
                {event.reaction ? (
                  <div className="alan-pulse-reaction">
                    {event.reaction.summary ? (
                      <p>{event.reaction.summary}</p>
                    ) : (
                      <p className="muted">
                        No reaction summary was returned for this event.
                      </p>
                    )}
                    <small>
                      {event.reaction.findings_count ?? 0} findings ·{" "}
                      {event.reaction.recommendations_count ?? 0} recommendations ·{" "}
                      {event.reaction.evidence_refs?.length ?? 0} evidence references
                    </small>
                    {event.reaction.evidence_refs &&
                    event.reaction.evidence_refs.length > 0 ? (
                      <ul className="alan-pulse-evidence" aria-label="Evidence references">
                        {event.reaction.evidence_refs.slice(0, 8).map((ref) => (
                          <li key={ref}>
                            <code>{ref}</code>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                    {event.reaction.artifact_ids &&
                    event.reaction.artifact_ids.length > 0 ? (
                      <p className="alan-pulse-links">
                        <Link to="/artifacts">
                          {event.reaction.artifact_ids.length} file
                          {event.reaction.artifact_ids.length === 1 ? "" : "s"}
                        </Link>
                      </p>
                    ) : null}
                    {event.reaction.proposal_ids &&
                    event.reaction.proposal_ids.length > 0 ? (
                      <ul className="alan-pulse-links">
                        {event.reaction.proposal_ids.slice(0, 5).map((id) => (
                          <li key={id}>
                            <Link to={approvalHref(id)}>Approval {id}</Link>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ) : (
                  <p className="muted">
                    {event.goal_id
                      ? "No reaction detail was returned for this event."
                      : "No linked goal was recorded for this event."}
                  </p>
                )}
              </div>
            </li>
          ))}
        </ul>
        <p className="alan-agent-note">{t("agentHandoff")}</p>
      </aside>
    </div>
  );
}
