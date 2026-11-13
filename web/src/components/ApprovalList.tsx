import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { api } from "../api/client";
import type { ApprovalCheck, ApprovalDetail, PendingAction } from "../api/types";
import { formatTimestamp, humanize, truncate } from "../lib/format";
import { useAsync } from "../lib/useAsync";
import {
  DataTable,
  EmptyState,
  ErrorState,
  JsonBlock,
  Loading,
  StatusBadge,
} from "./Ui";

const ACTION_FILTERS = [
  { value: "", label: "All actions" },
  { value: "SEND_PARENT_NOTIFICATION", label: "Parent notifications" },
  { value: "CREATE_LEAVE_REQUEST", label: "Staff leave" },
  { value: "ASSIGN_SUBSTITUTE", label: "Substitute coverage" },
];

function checkTone(check: ApprovalCheck) {
  if (!check.ok) return "critical" as const;
  return check.severity === "warning" ? "warning" as const : "good" as const;
}

function valueText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function ApprovalList({
  compact = false,
  onChanged,
  refreshToken = 0,
}: {
  compact?: boolean;
  onChanged?: () => void;
  refreshToken?: number;
}) {
  const [nonce, setNonce] = useState(0);
  const [reviewer, setReviewer] = useState("principal");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [actionFilter, setActionFilter] = useState("");
  const location = useLocation();
  const hashTarget = location.hash.replace(/^#/, "");
  const search = new URLSearchParams(location.search);
  const outreachKind = search.get("outreach_kind") || "";
  const batchId = search.get("batch_id") || "";
  const { data, error, loading } = useAsync(
    () =>
      api.approvals({
        action: actionFilter || undefined,
        outreach_kind: outreachKind || undefined,
        batch_id: batchId || undefined,
        limit: compact ? undefined : 100,
      }),
    [nonce, refreshToken, actionFilter, outreachKind, batchId, compact],
  );

  useEffect(() => {
    if (!hashTarget || !data) return;
    if (!data.pending_actions.some((row) => row.action_id === hashTarget)) return;
    setExpanded(hashTarget);
    document.getElementById(hashTarget)?.scrollIntoView({
      block: "center",
      behavior: "smooth",
    });
  }, [hashTarget, data]);

  async function decideBatch(decision: "approve" | "reject") {
    if (!batchId) return;
    setBusy(`batch:${batchId}`);
    setMessage(null);
    try {
      const result = await api.executeApprovalBatch({
        batch_id: batchId,
        decision,
        reviewer,
        note,
      });
      const counts = result.counts;
      setMessage(
        `Batch ${result.batch_id}: ${counts.executed ?? 0} executed, ` +
          `${counts.rejected ?? 0} rejected, ${counts.failed ?? 0} failed, ` +
          `${counts.blocked ?? 0} blocked.`,
      );
      setNonce((value) => value + 1);
      setExpanded(null);
      onChanged?.();
    } catch (problem) {
      setMessage(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusy(null);
    }
  }

  async function decide(
    action: PendingAction,
    decision: "approve" | "reject",
    force = false,
  ) {
    setBusy(action.action_id);
    setMessage(null);
    try {
      const result = await api.executeApproval(
        action.action_id,
        decision,
        reviewer,
        note,
        force,
      );
      setMessage(`${result.action_id}: ${result.message}`);
      setNonce((value) => value + 1);
      setExpanded(null);
      onChanged?.();
    } catch (problem) {
      setMessage(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusy(null);
    }
  }

  if (loading) return <Loading label="Loading approval queue…" />;
  if (error) {
    return <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} />;
  }
  if (!data || data.count === 0) {
    return (
      <EmptyState
        title={actionFilter ? "No actions match this filter." : "No actions waiting for approval."}
      />
    );
  }

  const rows = compact ? data.pending_actions.slice(0, 5) : data.pending_actions;

  return (
    <div className="approval-list">
      <div className="approval-controls">
        <label>
          Reviewer
          <input value={reviewer} onChange={(event) => setReviewer(event.target.value)} />
        </label>
        <label>
          Note
          <input value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        {!compact ? (
          <label>
            Filter
            <select
              value={actionFilter}
              onChange={(event) => {
                setActionFilter(event.target.value);
                setExpanded(null);
              }}
            >
              {ACTION_FILTERS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
        ) : null}
      </div>
      {outreachKind || batchId ? (
        <div className="button-row">
          {outreachKind ? (
            <StatusBadge tone="warning">
              {humanize(outreachKind)} notices
            </StatusBadge>
          ) : null}
          {batchId ? (
            <>
              <span className="muted">Batch {batchId}</span>
              <button
                type="button"
                className="btn btn-approve"
                disabled={busy === `batch:${batchId}`}
                onClick={() => void decideBatch("approve")}
              >
                {busy === `batch:${batchId}` ? "Executing batch…" : "Approve batch"}
              </button>
              <button
                type="button"
                className="btn btn-reject"
                disabled={busy === `batch:${batchId}`}
                onClick={() => void decideBatch("reject")}
              >
                Reject batch
              </button>
              <a
                className="btn btn-ghost"
                href={
                  outreachKind
                    ? `?outreach_kind=${encodeURIComponent(outreachKind)}`
                    : "?"
                }
              >
                Clear batch filter
              </a>
            </>
          ) : null}
        </div>
      ) : null}
      {message ? (
        <p className="inline-message" role="status">
          {message}
        </p>
      ) : null}
      <p className="muted">
        Showing {rows.length} of {data.count} pending action(s). Select an action ID
        to see why it was drafted, which evidence it used, and whether the host
        write can succeed.
      </p>
      <DataTable<PendingAction>
        columns={[
          {
            key: "action_id",
            header: "Action ID",
            render: (row) => (
              <button
                type="button"
                className="link-button"
                aria-expanded={expanded === row.action_id}
                onClick={() =>
                  setExpanded((current) =>
                    current === row.action_id ? null : row.action_id,
                  )
                }
              >
                {row.action_id}
              </button>
            ),
          },
          {
            key: "action",
            header: "Action",
            render: (row) => <StatusBadge tone="warning">{humanize(row.action)}</StatusBadge>,
          },
          {
            key: "reason",
            header: "What and why",
            render: (row) => (
              <span title={String(row.reason ?? "")}>
                {truncate(String(row.reason ?? "No staging reason recorded."), 140)}
              </span>
            ),
          },
          {
            key: "category",
            header: "Category",
            render: (row) => humanize(String(row.category ?? "WRITE")),
          },
          {
            key: "recipient",
            header: "Recipient",
            render: (row) => {
              const payload = row.payload ?? {};
              return String(
                payload.to ??
                  payload.parent_full_name ??
                  payload.teacher_name ??
                  "—",
              );
            },
          },
          {
            key: "created_at",
            header: "Created",
            render: (row) => formatTimestamp(String(row.created_at ?? "")),
          },
          {
            key: "decide",
            header: "Decision",
            render: (row) => (
              <span className="button-row">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() =>
                    setExpanded((current) =>
                      current === row.action_id ? null : row.action_id,
                    )
                  }
                >
                  Review
                </button>
                <button
                  type="button"
                  className="btn btn-approve"
                  disabled={busy === row.action_id}
                  onClick={() => void decide(row, "approve")}
                >
                  Approve
                </button>
                <button
                  type="button"
                  className="btn btn-reject"
                  disabled={busy === row.action_id}
                  onClick={() => void decide(row, "reject")}
                >
                  Reject
                </button>
              </span>
            ),
          },
        ]}
        rows={rows}
        rowKey={(row) => row.action_id}
        rowId={(row) => row.action_id}
        rowDetail={(row) =>
          expanded === row.action_id ? (
            <ApprovalDetailPanel
              actionId={row.action_id}
              reviewer={reviewer}
              note={note}
              busy={busy === row.action_id}
              refreshToken={nonce + refreshToken}
              onDecide={(decision, force) => void decide(row, decision, force)}
            />
          ) : null
        }
        empty="No actions waiting for approval."
      />
      {compact && data.count > rows.length ? (
        <p className="muted">{data.count - rows.length} more in the approval inbox.</p>
      ) : null}
    </div>
  );
}

function ApprovalDetailPanel({
  actionId,
  reviewer,
  note,
  busy,
  refreshToken,
  onDecide,
}: {
  actionId: string;
  reviewer: string;
  note: string;
  busy: boolean;
  refreshToken: number;
  onDecide: (decision: "approve" | "reject", force: boolean) => void;
}) {
  const [force, setForce] = useState(false);
  const { data, error, loading } = useAsync(
    () => api.approval(actionId),
    [actionId, refreshToken],
  );

  if (loading) return <Loading label={`Checking ${actionId}…`} />;
  if (error) return <ErrorState error={error} />;
  if (!data) return null;
  return (
    <ApprovalDetailBody
      data={data}
      reviewer={reviewer}
      note={note}
      busy={busy}
      force={force}
      onForce={setForce}
      onDecide={onDecide}
    />
  );
}

function ApprovalDetailBody({
  data,
  reviewer,
  note,
  busy,
  force,
  onForce,
  onDecide,
}: {
  data: ApprovalDetail;
  reviewer: string;
  note: string;
  busy: boolean;
  force: boolean;
  onForce: (value: boolean) => void;
  onDecide: (decision: "approve" | "reject", force: boolean) => void;
}) {
  const readiness = data.readiness;
  const basis = data.basis ?? {};
  const payload = data.payload ?? {};
  const recipient = data.recipient;
  const blocked = !readiness.ready;

  return (
    <div className="approval-detail">
      <header className="approval-detail-head">
        <div>
          <h3>
            {humanize(data.action)} · {data.action_id}
          </h3>
          <p className="muted">
            {humanize(data.category)} · School {data.school_id ?? "—"} · Created{" "}
            {formatTimestamp(String(data.created_at ?? ""))}
          </p>
        </div>
        <StatusBadge tone={blocked ? "critical" : "good"}>
          {blocked ? "Blocked by preflight" : "Ready to execute"}
        </StatusBadge>
      </header>

      <div className="approval-detail-grid">
        <section>
          <h4>Why this exists</h4>
          <p>{data.reason || "No staging reason recorded."}</p>
        </section>
        <section>
          <h4>Evidence and basis</h4>
          {Object.keys(basis).length === 0 ? (
            <p className="muted">No structured basis was recorded when this was staged.</p>
          ) : (
            <dl className="detail-list">
              {Object.entries(basis).map(([key, value]) => (
                <div key={key}>
                  <dt>{humanize(key)}</dt>
                  <dd>{valueText(value)}</dd>
                </div>
              ))}
            </dl>
          )}
        </section>
        <section>
          <h4>Recipient and target</h4>
          <dl className="detail-list">
            <div>
              <dt>Recipient</dt>
              <dd>
                {recipient?.name ? `${recipient.name} · ` : ""}
                {recipient?.emails?.join(", ") || valueText(payload.to)}
              </dd>
            </div>
            <div>
              <dt>Host target</dt>
              <dd>{data.write_target ?? "Simulated / no external write"}</dd>
            </div>
            <div>
              <dt>Student</dt>
              <dd>
                {valueText(payload.student_name)}
                {payload.grade_level ? ` · Grade ${String(payload.grade_level)}` : ""}
              </dd>
            </div>
          </dl>
        </section>
        <section>
          <h4>Preflight</h4>
          <ul className="check-list">
            {readiness.checks.map((check) => (
              <li key={`${check.code}-${check.detail}`}>
                <StatusBadge tone={checkTone(check)}>
                  {check.severity === "warning" ? "Note" : check.ok ? "Pass" : "Blocked"}
                </StatusBadge>
                <span>
                  <strong>{humanize(check.code)}.</strong> {check.detail}
                  <small className="muted"> Source: {check.source}</small>
                </span>
              </li>
            ))}
          </ul>
          {readiness.outbox ? (
            <p className="muted">
              Outbox #{readiness.outbox.id}: {readiness.outbox.status} ·{" "}
              {readiness.outbox.attempts} attempt(s)
              {readiness.outbox.last_error ? ` · ${readiness.outbox.last_error}` : ""}
            </p>
          ) : null}
        </section>
      </div>

      {blocked ? (
        <label className="force-row">
          <input
            type="checkbox"
            checked={force}
            onChange={(event) => onForce(event.target.checked)}
          />
          Force execution despite blockers (the write may fail and will be recorded
          in the outbox)
        </label>
      ) : null}

      <div className="button-row">
        <button
          type="button"
          className="btn btn-approve"
          disabled={busy || (blocked && !force)}
          onClick={() => onDecide("approve", force)}
        >
          {busy ? "Executing…" : "Approve"}
        </button>
        <button
          type="button"
          className="btn btn-reject"
          disabled={busy}
          onClick={() => onDecide("reject", false)}
        >
          Reject
        </button>
        <span className="muted">
          Reviewer: {reviewer}
          {note ? ` · Note: ${note}` : ""}
        </span>
      </div>
      <JsonBlock value={payload} label="Raw staged payload" />
    </div>
  );
}
