// Approvals inbox — the calm decision surface.
//
// Alan prepares; a named human decides. Each waiting item is reduced to
// what a person needs in the moment: what it is, why Alan prepared it, who
// it is for, and whether the checks passed. There are deliberately no
// identifiers, payloads, contact details or technical codes here — the
// decision is the existing approval endpoint, unchanged.
//
// Decisions happen inside the expanded item, one at a time, so nothing is
// approved by accident while scanning. A blocked item cannot be approved
// unless the person explicitly ticks "approve anyway" (the audited force
// override the backend already supports).

import { useState } from "react";
import { api } from "../api/client";
import type { PendingAction } from "../api/types";
import { formatTimestamp } from "../lib/format";
import { useAsync } from "../lib/useAsync";
import {
  approvalTitle,
  cleanCheckDetail,
  groupPendingByAction,
  recipientName,
  studentName,
} from "../lib/approvalsInbox";
import { useLocale } from "./LocaleProvider";
import { EmptyState, ErrorState, Loading, Section } from "./Ui";

type Decision = "approve" | "reject";

export function ApprovalsInbox() {
  const { t } = useLocale();
  const [nonce, setNonce] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const { data, error, loading } = useAsync(
    () => api.approvals({ limit: 100 }),
    [nonce],
  );

  async function decide(actionId: string, decision: Decision, force = false) {
    setBusyId(actionId);
    setMessage(null);
    try {
      await api.executeApproval(actionId, decision, "principal", "", force);
      setMessage(
        decision === "approve" ? t("approvalDoneApproved") : t("approvalDoneRejected"),
      );
      setExpandedId(null);
      setNonce((value) => value + 1);
    } catch (problem) {
      setMessage(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusyId(null);
    }
  }

  if (loading) return <Loading label={t("approvalsLoading")} />;
  if (error) {
    return <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} />;
  }
  if (!data || data.count === 0) {
    return (
      <EmptyState
        title={t("approvalsEmptyTitle")}
        detail={t("approvalsEmptyDetail")}
      />
    );
  }

  const groups = groupPendingByAction(data.pending_actions);

  return (
    <div className="appr-inbox" data-testid="approvals-inbox">
      <p className="muted appr-count">
        {t("waitingForYouDetail", { count: data.count })}
      </p>
      {message ? (
        <p className="inline-message" role="status">
          {message}
        </p>
      ) : null}

      <div className="appr-groups">
        {groups.map((group) => (
          <Section
            key={group.key}
            title={group.label}
            count={group.items.length}
            defaultOpen
            testId={`approvals-group-${group.key}`}
          >
            <ul className="appr-list">
              {group.items.map((item) => (
                <ApprovalsInboxItem
                  key={item.action_id}
                  item={item}
                  expanded={expandedId === item.action_id}
                  busy={busyId === item.action_id}
                  onToggle={() =>
                    setExpandedId((current) =>
                      current === item.action_id ? null : item.action_id,
                    )
                  }
                  onDecide={(decision, force) =>
                    void decide(item.action_id, decision, force)
                  }
                />
              ))}
            </ul>
          </Section>
        ))}
      </div>
    </div>
  );
}

function ApprovalsInboxItem({
  item,
  expanded,
  busy,
  onToggle,
  onDecide,
}: {
  item: PendingAction;
  expanded: boolean;
  busy: boolean;
  onToggle: () => void;
  onDecide: (decision: Decision, force?: boolean) => void;
}) {
  const { t } = useLocale();
  const who = recipientName(item);
  const when = item.created_at ? formatTimestamp(item.created_at) : null;

  return (
    <li className="appr-card">
      <div className="appr-card-head">
        <div>
          <p className="appr-title">{approvalTitle(item)}</p>
          <p className="muted appr-meta">
            {[who ? t("approvalForName", { name: who }) : null, when]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        <button
          type="button"
          className="btn btn-ghost appr-toggle"
          aria-expanded={expanded}
          onClick={onToggle}
        >
          {expanded ? t("approvalDetailsHide") : t("approvalDetailsShow")}
        </button>
      </div>
      {expanded ? (
        <ApprovalItemDetail item={item} busy={busy} onDecide={onDecide} />
      ) : null}
    </li>
  );
}

function ApprovalItemDetail({
  item,
  busy,
  onDecide,
}: {
  item: PendingAction;
  busy: boolean;
  onDecide: (decision: Decision, force?: boolean) => void;
}) {
  const { t } = useLocale();
  const [forceAnyway, setForceAnyway] = useState(false);
  // The detail (readiness checks) loads only when a person opens the item.
  const { data, error, loading } = useAsync(() => api.approval(item.action_id), [
    item.action_id,
  ]);

  if (loading) return <p className="muted appr-detail">{t("approvalsLoading")}</p>;
  if (error) {
    return (
      <div className="appr-detail">
        <ErrorState error={error} />
      </div>
    );
  }
  if (!data) return null;

  const blocked = !data.readiness.ready;
  const attention = data.readiness.checks.filter(
    (check) => !check.ok || check.severity === "warning",
  );
  const student = studentName(data) ?? studentName(item);
  const who = recipientName(data) ?? recipientName(item);

  return (
    <div className="appr-detail">
      <section>
        <h3>{t("approvalWhy")}</h3>
        <p>{(data.reason ?? "").trim() || approvalTitle(item)}</p>
        {who || student ? (
          <p className="muted">
            {[
              who ? t("approvalForName", { name: who }) : null,
              student ? `${t("approvalStudent")}: ${student}` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        ) : null}
      </section>

      <section>
        <h3>{t("approvalChecksTitle")}</h3>
        {blocked ? (
          <>
            <p className="appr-blocked">{t("approvalBlocked")}</p>
            <ul className="appr-checks">
              {attention
                .filter((check) => !check.ok)
                .map((check) => (
                  <li key={`${check.code}-${check.detail}`} className="appr-check-bad">
                    {cleanCheckDetail(check.detail)}
                  </li>
                ))}
            </ul>
          </>
        ) : (
          <>
            <p className="appr-ready">{t("approvalReady")}</p>
            {attention.length > 0 ? (
              <ul className="appr-checks">
                {attention.map((check) => (
                  <li
                    key={`${check.code}-${check.detail}`}
                    className="appr-check-warn"
                  >
                    {cleanCheckDetail(check.detail)}
                  </li>
                ))}
              </ul>
            ) : null}
          </>
        )}
      </section>

      {blocked ? (
        <label className="appr-force">
          <input
            type="checkbox"
            checked={forceAnyway}
            onChange={(event) => setForceAnyway(event.target.checked)}
          />
          {t("approvalApproveAnyway")}
        </label>
      ) : null}

      <div className="button-row appr-actions">
        <button
          type="button"
          className="btn btn-approve"
          disabled={busy || (blocked && !forceAnyway)}
          onClick={() => onDecide("approve", blocked && forceAnyway)}
        >
          {busy ? t("approvalWorking") : t("approvalApprove")}
        </button>
        <button
          type="button"
          className="btn btn-reject"
          disabled={busy}
          onClick={() => onDecide("reject", false)}
        >
          {t("approvalReject")}
        </button>
      </div>
    </div>
  );
}
