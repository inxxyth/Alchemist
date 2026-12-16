import { useEffect, useState } from "react";

import {
  approveApproval,
  fetchApprovals,
  rejectApproval,
  setApprovalDeferred,
} from "../api/approvals";
import { formatDateTime, plainStatus, plainText } from "../plain";
import type {
  ApprovalDecisionResponse,
  ApprovalItem,
  ApprovalsResponse,
} from "../types";

type InboxTab = "waiting" | "deferred" | "decided";

interface BannerState {
  tone: "ok" | "warn" | "info";
  text: string;
}

function isPending(item: ApprovalItem): boolean {
  return item.status === "PENDING_HUMAN_APPROVAL";
}

function statusLabel(item: ApprovalItem): string {
  if (isPending(item)) return item.deferred ? "Kept for later" : "Waiting for approval";
  return plainStatus(item.status);
}

function statusTone(item: ApprovalItem): string {
  if (isPending(item)) return item.deferred ? "is-deferred" : "is-waiting";
  if (item.status === "APPROVED") return "is-approved";
  if (item.status === "REJECTED") return "is-rejected";
  return "is-neutral";
}

export function ApprovalInbox({
  focusApprovalId,
  onChanged,
  onReviseRejection,
}: {
  focusApprovalId?: string | null;
  onChanged?: (response: ApprovalDecisionResponse) => void;
  onReviseRejection?: (goal: string) => void;
}) {
  const [data, setData] = useState<ApprovalsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tab, setTab] = useState<InboxTab>("waiting");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [banner, setBanner] = useState<BannerState | null>(null);

  const load = () => {
    setLoading(true);
    setLoadError(null);
    fetchApprovals()
      .then((response) => {
        setData(response);
        setLoading(false);
      })
      .catch((err: unknown) => {
        setLoading(false);
        setLoadError(
          err instanceof Error && err.message
            ? err.message
            : "The approval inbox couldn't load right now. Please try again.",
        );
      });
  };

  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    if (!focusApprovalId || !data) return;
    const item = data.approvals.find((entry) => entry.approval_id === focusApprovalId);
    if (!item) return;
    if (isPending(item)) setTab(item.deferred ? "deferred" : "waiting");
    else setTab("decided");
    const timer = window.setTimeout(() => {
      const node = document.getElementById(`approval-card-${focusApprovalId}`);
      if (node) node.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 80);
    return () => window.clearTimeout(timer);
  }, [focusApprovalId, data]);

  const approvals = data?.approvals ?? [];
  const counts = data?.counts ?? {
    pending: 0,
    deferred: 0,
    approved: 0,
    rejected: 0,
  };
  const waitingItems = approvals.filter((item) => isPending(item) && !item.deferred);
  const deferredItems = approvals.filter((item) => isPending(item) && item.deferred);
  const decidedItems = approvals.filter((item) => !isPending(item));
  const visibleItems =
    tab === "waiting" ? waitingItems : tab === "deferred" ? deferredItems : decidedItems;
  const decidedCount = counts.approved + counts.rejected;

  const handleApprove = (item: ApprovalItem) => {
    if (busyId) return;
    setBusyId(item.approval_id);
    setDecisionError(null);
    approveApproval(item.approval_id)
      .then((response) => {
        setData({ approvals: response.approvals, counts: response.counts });
        onChanged?.(response);
        setBanner({
          tone: "ok",
          text: `Approved “${plainText(item.title)}”. Your decision is recorded in the audit log and the item is no longer waiting on Today or elsewhere in the platform. In the live app, approved actions move to the replay-safe outbox; this preview does not execute or send them.`,
        });
        setRejectingId(null);
        setRejectReason("");
        setBusyId(null);
      })
      .catch((err: unknown) => {
        setBusyId(null);
        setDecisionError(
          err instanceof Error && err.message
            ? err.message
            : "That approval couldn't be recorded just now. Please try again.",
        );
      });
  };

  const handleReject = (item: ApprovalItem) => {
    if (busyId) return;
    if (!rejectReason.trim()) {
      setDecisionError("Add a short reason before rejecting this action.");
      return;
    }
    setBusyId(item.approval_id);
    setDecisionError(null);
    rejectApproval(item.approval_id, rejectReason.trim())
      .then((response) => {
        setData({ approvals: response.approvals, counts: response.counts });
        onChanged?.(response);
        setBanner({
          tone: "warn",
          text: `Rejected “${plainText(item.title)}”. Nothing was sent or changed, the reason is saved, and it is closed so it will not be asked for approval again. You can prepare a revised draft in Work if needed.`,
        });
        setRejectingId(null);
        setRejectReason("");
        setBusyId(null);
      })
      .catch((err: unknown) => {
        setBusyId(null);
        setDecisionError(
          err instanceof Error && err.message
            ? err.message
            : "That rejection couldn't be recorded just now. Please try again.",
        );
      });
  };

  const handleDefer = (item: ApprovalItem, deferred: boolean) => {
    if (busyId) return;
    setBusyId(item.approval_id);
    setDecisionError(null);
    setApprovalDeferred(item.approval_id, deferred)
      .then((response) => {
        setData({ approvals: response.approvals, counts: response.counts });
        onChanged?.(response);
        setBanner({
          tone: "info",
          text: deferred
            ? `Kept “${plainText(item.title)}” for later. It moved out of waiting on Today, stays in your inbox and nothing has been sent.`
            : `Returned “${plainText(item.title)}” to waiting for approval. It is back on Today.`,
        });
        setBusyId(null);
      })
      .catch((err: unknown) => {
        setBusyId(null);
        setDecisionError(
          err instanceof Error && err.message
            ? err.message
            : "That approval couldn't be updated just now. Please try again.",
        );
      });
  };

  return (
    <section className="enterprise-approvals">
      <header className="ent-view-head ent-approvals-head">
        <div className="ent-view-head-main">
          <div className="ent-eyebrow">Approval inbox</div>
          <h2>Approvals waiting for you</h2>
          <p>
            Every action prepared by Alan or staff lands here first. Review the complete card,
            then approve, reject or keep it for later. Nothing is sent or changed until a named
            person approves it.
          </p>
        </div>
        <div className="ent-approval-summary-tiles" aria-label="Approval summary">
          <span className="ent-approval-tile is-waiting">
            <strong>{counts.pending}</strong>
            <span>Waiting</span>
          </span>
          <span className="ent-approval-tile is-deferred">
            <strong>{counts.deferred}</strong>
            <span>Kept for later</span>
          </span>
          <span className="ent-approval-tile is-approved">
            <strong>{counts.approved}</strong>
            <span>Approved</span>
          </span>
          <span className="ent-approval-tile is-rejected">
            <strong>{counts.rejected}</strong>
            <span>Rejected</span>
          </span>
        </div>
      </header>

      <div className="ent-approval-tabs" role="tablist" aria-label="Approval inbox filters">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "waiting"}
          className={tab === "waiting" ? "ent-approval-tab is-active" : "ent-approval-tab"}
          onClick={() => setTab("waiting")}
        >
          Waiting for approval <span>{counts.pending}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "deferred"}
          className={tab === "deferred" ? "ent-approval-tab is-active" : "ent-approval-tab"}
          onClick={() => setTab("deferred")}
        >
          Kept for later <span>{counts.deferred}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "decided"}
          className={tab === "decided" ? "ent-approval-tab is-active" : "ent-approval-tab"}
          onClick={() => setTab("decided")}
        >
          Decided <span>{decidedCount}</span>
        </button>
      </div>

      {banner ? (
        <div
          className={`ent-decision-banner is-${banner.tone}`}
          role="status"
          data-decision-banner={banner.tone}
        >
          <span>{banner.text}</span>
          <button
            type="button"
            className="ent-banner-dismiss"
            aria-label="Dismiss message"
            onClick={() => setBanner(null)}
          >
            ×
          </button>
        </div>
      ) : null}

      {loading && !data ? (
        <section className="ent-investigate-loading" aria-live="polite" aria-busy="true">
          <span className="ent-thinking-dots" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <div>
            <strong>Loading your approval inbox</strong>
            <p>Fetching the actions that need a named person to decide.</p>
          </div>
        </section>
      ) : null}

      {loadError ? (
        <section className="ent-error-card" role="alert">
          <h3>The approval inbox couldn't load</h3>
          <p>{loadError}</p>
          <button type="button" className="ent-secondary-btn" onClick={load}>
            Try again
          </button>
        </section>
      ) : null}

      {data && visibleItems.length === 0 ? (
        <section className="ent-approval-empty">
          <h3>
            {tab === "waiting"
              ? "Nothing is waiting for approval right now"
              : tab === "deferred"
                ? "Nothing is kept for later"
                : "No decisions recorded yet"}
          </h3>
          <p>
            {tab === "waiting"
              ? "When Alan prepares a communication or task in Work mode, or a review needs a named-person decision, it will appear here."
              : tab === "deferred"
                ? "Use Keep for later on an approval to come back to it without losing the card."
                : "Approved and rejected actions appear here with the decision recorded in the audit log."}
          </p>
        </section>
      ) : null}

      {data ? (
        <div className="ent-approval-list-full">
          {visibleItems.map((item) => {
            const focused = focusApprovalId === item.approval_id;
            const busy = busyId === item.approval_id;
            const rejecting = rejectingId === item.approval_id;
            const evidenceLabel =
              item.evidence_count > 0
                ? `${item.evidence_count} school ${item.evidence_count === 1 ? "record" : "records"} linked`
                : "No investigation records linked";
            return (
              <article
                key={item.approval_id}
                id={`approval-card-${item.approval_id}`}
                className={focused ? "ent-approval-full is-focused" : "ent-approval-full"}
                data-approval-id={item.approval_id}
                data-approval-status={item.status}
                data-action-type={item.action_type}
                data-deferred={item.deferred ? "true" : "false"}
              >
                <div className="ent-approval-card-top">
                  <div className="ent-approval-badges">
                    <span className={`ent-approval-status-pill ${statusTone(item)}`}>
                      {statusLabel(item)}
                    </span>
                    <span className="ent-proposed-tag">{plainText(item.action_type_label)}</span>
                    <span className="ent-approval-origin">From {item.origin_label}</span>
                  </div>
                  <span className="ent-approval-created">
                    Prepared {formatDateTime(item.created_at)}
                  </span>
                </div>

                <h3>{plainText(item.title)}</h3>
                <p className="ent-approval-summary">{plainText(item.rationale)}</p>

                <div className="ent-approval-facts">
                  <span>{plainText(item.prepared_by)}</span>
                  <span>{item.channel_label}</span>
                  {item.audience ? <span>For: {plainText(item.audience)}</span> : null}
                  <span>{evidenceLabel}</span>
                </div>

                <div className="ent-approval-grid">
                  <section className="ent-approval-section">
                    <h4>Why this came to you</h4>
                    <p>{plainText(item.why_this)}</p>
                    {item.linked_investigations.length > 0 ? (
                      <div className="ent-linked-investigations">
                        <span className="ent-linked-label">Where this came from</span>
                        <ul>
                          {item.linked_investigations.map((summary) => (
                            <li key={summary}>{plainText(summary)}</li>
                          ))}
                        </ul>
                      </div>
                    ) : null}
                  </section>

                  {item.body ? (
                    <section className="ent-approval-section">
                      <h4>Draft ready for review</h4>
                      {item.subject ? (
                        <p className="ent-work-subject">
                          <strong>Subject:</strong> {plainText(item.subject)}
                        </p>
                      ) : null}
                      <pre className="ent-work-draft-body">{item.body}</pre>
                    </section>
                  ) : null}

                  <section className="ent-approval-section">
                    <h4>Who and where</h4>
                    <dl className="ent-detail-meta">
                      <dt>Prepared by</dt>
                      <dd>{plainText(item.prepared_by)}</dd>
                      <dt>Kind of action</dt>
                      <dd>{item.action_class_label}</dd>
                      <dt>Channel</dt>
                      <dd>{item.channel_label}</dd>
                      {item.audience ? (
                        <>
                          <dt>Audience</dt>
                          <dd>{plainText(item.audience)}</dd>
                        </>
                      ) : null}
                      <dt>How far Alan can act</dt>
                      <dd>{item.autonomy_label}</dd>
                      <dt>Authority needed</dt>
                      <dd>
                        {item.required_approver_roles.length > 0
                          ? item.required_approver_roles.join(", ")
                          : "Any named staff member with authority"}
                      </dd>
                      <dt>Evidence linked</dt>
                      <dd>{evidenceLabel}</dd>
                      <dt>Expires</dt>
                      <dd>{formatDateTime(item.expires_at)}</dd>
                    </dl>
                  </section>
                </div>

                {item.risk_notes.length > 0 ? (
                  <section className="ent-approval-section ent-approval-safeguards">
                    <h4>Before this runs</h4>
                    <ul>
                      {item.risk_notes.map((note) => (
                        <li key={note}>{plainText(note)}</li>
                      ))}
                    </ul>
                  </section>
                ) : null}

                <p className="ent-gate-note ent-approval-gate-note">
                  {isPending(item)
                    ? "Nothing has been sent or changed yet. Your decision is recorded in the audit log. Preview only — in the live app, approved actions execute through the replay-safe outbox and connected systems."
                    : item.status === "APPROVED"
                      ? "Decision recorded in the audit log. Preview only — nothing is sent or executed here; in the live app, an approved action moves through the replay-safe outbox to the connected system."
                      : "Decision recorded in the audit log. Nothing has been sent or changed, and this preview does not execute actions."}
                </p>

                {decisionError && (focused || rejecting || busy) ? (
                  <p className="ent-reject-error" role="alert">
                    {decisionError}
                  </p>
                ) : null}

                {isPending(item) ? (
                  <div className="ent-approval-decision">
                    {rejecting ? (
                      <div className="ent-reject-panel">
                        <label htmlFor={`reject-reason-${item.approval_id}`}>
                          Why are you rejecting this?{" "}
                          <span>This reason is recorded in the audit log.</span>
                        </label>
                        <textarea
                          id={`reject-reason-${item.approval_id}`}
                          className="ent-reject-input"
                          rows={2}
                          value={rejectReason}
                          onChange={(event) => setRejectReason(event.target.value)}
                          placeholder="Add a short reason, for example: check the data quality first."
                          disabled={busy}
                        />
                        <div className="ent-reject-actions">
                          <button
                            type="button"
                            className="ent-secondary-btn"
                            onClick={() => {
                              setRejectingId(null);
                              setRejectReason("");
                              setDecisionError(null);
                            }}
                            disabled={busy}
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            className="ent-approval-reject is-confirm"
                            onClick={() => handleReject(item)}
                            disabled={busy || !rejectReason.trim()}
                          >
                            {busy ? "Saving…" : "Confirm rejection"}
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="ent-approval-actions">
                        <button
                          type="button"
                          className="ent-approval-approve"
                          onClick={() => handleApprove(item)}
                          disabled={busy}
                        >
                          {busy ? "Saving…" : "Approve action"}
                        </button>
                        <button
                          type="button"
                          className="ent-approval-reject"
                          onClick={() => {
                            setRejectingId(item.approval_id);
                            setRejectReason("");
                            setDecisionError(null);
                          }}
                          disabled={busy}
                        >
                          Reject
                        </button>
                        <button
                          type="button"
                          className="ent-secondary-btn"
                          onClick={() => handleDefer(item, !item.deferred)}
                          disabled={busy}
                        >
                          {item.deferred ? "Return to waiting" : "Keep for later"}
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <div
                    className={
                      item.status === "APPROVED"
                        ? "ent-decision-record is-approved"
                        : item.status === "REJECTED"
                          ? "ent-decision-record is-rejected"
                          : "ent-decision-record is-neutral"
                    }
                  >
                    <strong>{item.outcome_label || plainStatus(item.status)}</strong>
                    {item.decided_at ? (
                      <span> · {formatDateTime(item.decided_at)}</span>
                    ) : null}
                    {item.decision_reason ? (
                      <span>
                        {" "}
                        · {item.status === "REJECTED" ? "Reason: " : "Note: "}
                        {item.decision_reason}
                      </span>
                    ) : null}
                    {item.next_step ? <p>{plainText(item.next_step)}</p> : null}
                    {item.status === "REJECTED" && onReviseRejection && item.rework_prompt ? (
                      <div className="ent-rejection-actions">
                        <button
                          type="button"
                          className="ent-secondary-btn"
                          onClick={() => onReviseRejection(item.rework_prompt as string)}
                        >
                          Prepare a revised draft in Work
                        </button>
                      </div>
                    ) : null}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}
