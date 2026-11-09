import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../api/client";
import type {
  AgentRun,
  ApprovalDetail,
  SinkerPreview,
} from "../api/types";
import {
  EmptyState,
  ErrorState,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/Ui";
import {
  approvalHref,
  guardrailRows,
  offlineLabel,
  statusTone,
} from "../lib/agent";
import {
  DRIFT_OPTIONS,
  PORTAL_GOAL,
  executedSummary,
  fieldsSummary,
  parity409Summary,
  saveLabel,
  sinkerRows,
  snapshotLabel,
} from "../lib/sinker";
import { useAsync } from "../lib/useAsync";

function approvalIdFromRun(run: AgentRun): string {
  const propose = [...(run.steps ?? [])]
    .reverse()
    .find((step) => step.phase === "PROPOSE");
  return String(
    propose?.approval_id ?? run.outcome?.["approval_id"] ?? "",
  );
}

export function Sinker() {
  const [goal, setGoal] = useState(PORTAL_GOAL);
  const [approvalId, setApprovalId] = useState("");
  const [run, setRun] = useState<AgentRun | null>(null);
  const [preview, setPreview] = useState<SinkerPreview | null>(null);
  const [detail, setDetail] = useState<ApprovalDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [drift, setDrift] = useState("");
  const [execText, setExecText] = useState<string | null>(null);
  const [execBusy, setExecBusy] = useState(false);
  const [visibleCount, setVisibleCount] = useState(0);
  const [nonce, setNonce] = useState(0);
  const health = useAsync(() => api.health(), [nonce]);

  // Visible field-by-field fill: reveal one resolved field every ~260 ms.
  useEffect(() => {
    if (!preview) return;
    const total = preview.fields.length;
    setVisibleCount(0);
    if (total === 0) return;
    const timer = setInterval(
      () => setVisibleCount((count) => Math.min(count + 1, total)),
      260,
    );
    return () => clearInterval(timer);
  }, [preview]);

  async function loadPreview(id: string, driftMode: string = drift) {
    const [staged, approval] = await Promise.all([
      api.sinkerPreview(id, driftMode || undefined),
      api.approval(id).catch(() => null),
    ]);
    setPreview(staged);
    setDetail(approval);
  }

  async function runGoal() {
    setBusy(true);
    setError(null);
    try {
      const stagedRun = await api.runAgent(goal);
      const id = approvalIdFromRun(stagedRun);
      if (!id) {
        setError(new Error("No portal approval staged for this goal."));
        return;
      }
      setRun(stagedRun);
      setApprovalId(id);
      setDrift("");
      setExecText(null);
      await loadPreview(id, "");
    } catch (problem) {
      setError(problem);
    } finally {
      setBusy(false);
    }
  }

  async function changeDrift(next: string) {
    setDrift(next);
    setExecText(null);
    if (!approvalId.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await loadPreview(approvalId.trim(), next);
    } catch (problem) {
      setError(problem);
    } finally {
      setBusy(false);
    }
  }

  async function attemptExecute() {
    if (!preview || !detail) return;
    setExecBusy(true);
    setExecText(null);
    try {
      const body = await api.sinkerExecute({
        action_id: preview.approval_id,
        portal_target: preview.portal_target,
        payload: detail.payload ?? {},
        drift: drift || undefined,
      });
      setExecText(executedSummary(body));
    } catch (problem) {
      if (problem instanceof ApiError) {
        const inner =
          problem.detail && typeof problem.detail === "object"
            ? (problem.detail as Record<string, unknown>)
            : {};
        const code = String(inner.code ?? "");
        setExecText(
          code === "DOM_PARITY_MISMATCH"
            ? parity409Summary(inner)
            : `${problem.status} ${code} — ${problem.message}`,
        );
      } else {
        setExecText(String(problem));
      }
    } finally {
      setExecBusy(false);
      // The approval's readiness/outbox picture changed; refresh it.
      api
        .approval(preview.approval_id)
        .then(setDetail)
        .catch(() => undefined);
    }
  }

  async function loadById() {
    const id = approvalId.trim();
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      setRun(null);
      await loadPreview(id);
    } catch (problem) {
      setError(problem);
    } finally {
      setBusy(false);
    }
  }

  const rows = preview ? sinkerRows(preview) : [];
  const gate = run ? guardrailRows(run, null) : [];

  return (
    <div className="page">
      <PageHeader
        title="Portal sinker"
        subtitle="The agent stages a portal fill and proves it against the reviewed snapshot, field by field. Save stays disabled until a human approves."
        actions={
          <>
            <span className="agent-offline-chip" data-testid="sinker-offline">
              {offlineLabel(health.data)}
            </span>
            <button
              type="button"
              className="btn"
              onClick={() => setNonce((value) => value + 1)}
            >
              Refresh
            </button>
          </>
        }
      />

      <form
        className="card sinker-controls"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy) void runGoal();
        }}
      >
        <label>
          Goal
          <textarea
            data-testid="sinker-goal"
            value={goal}
            rows={2}
            onChange={(event) => setGoal(event.target.value)}
          />
        </label>
        <div className="agent-goal-actions">
          <button
            type="submit"
            className="btn btn-primary"
            data-testid="sinker-run"
            disabled={busy || goal.trim().length < 3}
          >
            {busy ? "Staging…" : "Run portal goal"}
          </button>
          <span className="muted">then open the split-screen below</span>
        </div>
        <label>
          Or open a staged approval
          <input
            data-testid="sinker-approval-id"
            value={approvalId}
            onChange={(event) => setApprovalId(event.target.value)}
            placeholder="ACT-00000"
          />
        </label>
        <div className="agent-goal-actions">
          <button
            type="button"
            className="btn btn-ghost"
            data-testid="sinker-load"
            disabled={busy || approvalId.trim().length < 3}
            onClick={() => void loadById()}
          >
            Load approval
          </button>
          <label className="sinker-drift-label">
            Portal drift (demo)
            <select
              data-testid="sinker-drift"
              value={drift}
              onChange={(event) => void changeDrift(event.target.value)}
              disabled={busy || !preview}
            >
              {DRIFT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn btn-primary"
            data-testid="sinker-execute"
            disabled={execBusy || !preview || !detail}
            onClick={() => void attemptExecute()}
          >
            {execBusy ? "Executing…" : "Attempt execution against this snapshot"}
          </button>
        </div>
        {execText ? (
          <div
            className="sinker-execution"
            role="status"
            data-testid="sinker-execute-result"
          >
            {execText}
          </div>
        ) : null}
      </form>

      {error ? <ErrorState error={error} onRetry={() => void runGoal()} /> : null}

      {preview ? (
        <div className="sinker-grid">
          <section
            className="card sinker-panel"
            aria-label="Staged approval"
            data-testid="sinker-approval"
          >
            <h2>Staged approval</h2>
            <dl className="agent-gate">
              <div className="agent-gate-row tone-warning">
                <dt>Approval</dt>
                <dd>
                  <Link
                    to={approvalHref(preview.approval_id)}
                    data-testid="sinker-approval-link"
                  >
                    #{preview.approval_id}
                  </Link>
                </dd>
              </div>
              <div className="agent-gate-row tone-neutral">
                <dt>Action</dt>
                <dd>{preview.action}</dd>
              </div>
              <div className="agent-gate-row tone-neutral">
                <dt>Status</dt>
                <dd>
                  <StatusBadge tone={statusTone(preview.approval_status)}>
                    {preview.approval_status}
                  </StatusBadge>
                </dd>
              </div>
              <div className="agent-gate-row tone-neutral">
                <dt>Target</dt>
                <dd>{preview.portal_target}</dd>
              </div>
              <div className="agent-gate-row tone-neutral">
                <dt>Snapshot</dt>
                <dd>{snapshotLabel(preview)}</dd>
              </div>
              <div className="agent-gate-row tone-good">
                <dt>Fields</dt>
                <dd data-testid="sinker-fields-summary">
                  {fieldsSummary(preview)}
                </dd>
              </div>
              <div className="agent-gate-row tone-good">
                <dt>save_clicked</dt>
                <dd>FALSE</dd>
              </div>
              {detail?.readiness?.write_target ? (
                <div className="agent-gate-row tone-neutral">
                  <dt>Write target</dt>
                  <dd>{String(detail.readiness.write_target)}</dd>
                </div>
              ) : null}
            </dl>
            <p className="sinker-next">
              Nothing was written.{" "}
              <Link to={approvalHref(preview.approval_id)}>
                Review approval {preview.approval_id} →
              </Link>
            </p>
            {gate.length > 0 ? (
              <>
                <h3 className="sinker-subhead">Invariant gate</h3>
                <dl className="agent-gate" data-testid="sinker-guardrails">
                  {gate.map((row) => (
                    <div
                      key={row.label}
                      className={`agent-gate-row tone-${row.tone}`}
                    >
                      <dt>{row.label}</dt>
                      <dd>{row.value}</dd>
                    </div>
                  ))}
                </dl>
              </>
            ) : null}
            {detail?.readiness?.checks?.length ? (
              <>
                <h3 className="sinker-subhead">Approval readiness</h3>
                <ul className="sinker-checks">
                  {detail.readiness.checks.map((check) => (
                    <li key={check.code}>
                      <StatusBadge
                        tone={
                          check.ok
                            ? "good"
                            : check.severity === "warning"
                              ? "warning"
                              : "critical"
                        }
                      >
                        {check.code}
                      </StatusBadge>
                      <span>{check.detail}</span>
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </section>

          <section
            className="card sinker-panel"
            aria-label="Mock portal"
            data-testid="sinker-form"
          >
            <h2>
              Mock portal — {preview.portal_target}
              <span className="muted sinker-snapshot-note">
                {" "}
                ({snapshotLabel(preview)})
              </span>
            </h2>
            {preview.unresolved.length > 0 ? (
              <div
                className="sinker-unresolved"
                role="alert"
                data-testid="sinker-unresolved"
              >
                Unresolved on this snapshot:{" "}
                {preview.unresolved.join(", ")} — the sinker refuses with{" "}
                <code>409 DOM_PARITY_MISMATCH</code> rather than skipping a
                field.
              </div>
            ) : null}
            <ol className="sinker-fields" data-testid="sinker-fields">
              {rows.map((row) => {
                const revealed = row.position <= visibleCount;
                return (
                  <li
                    key={row.key}
                    className="sinker-field"
                    data-state={revealed ? "filled" : "pending"}
                    data-testid={`sinker-field-${row.key}`}
                  >
                    <span className="sinker-position">{row.position}</span>
                    <label className="sinker-label">
                      {row.label}
                      <code className="sinker-selector">{row.selector}</code>
                      <input
                        type="text"
                        readOnly
                        disabled
                        value={revealed ? row.value : ""}
                        placeholder="…"
                        aria-label={row.label}
                      />
                    </label>
                    <span className="sinker-field-meta">
                      <StatusBadge
                        tone={
                          !revealed
                            ? "neutral"
                            : row.wouldMatch
                              ? "good"
                              : "critical"
                        }
                      >
                        {revealed
                          ? row.wouldMatch
                            ? "would read back"
                            : "mismatch"
                          : "pending"}
                      </StatusBadge>
                      <span className="muted mono">{row.matchStrategy}</span>
                    </span>
                  </li>
                );
              })}
            </ol>
            <div className="sinker-save">
              <button
                type="button"
                className="btn btn-primary"
                data-testid="sinker-save"
                disabled
              >
                Save
              </button>
              <span className="muted" data-testid="sinker-save-label">
                {saveLabel(preview)}
              </span>
            </div>
          </section>
        </div>
      ) : busy ? (
        <Loading label="Staging the portal fill…" />
      ) : (
        <EmptyState
          title="No staged portal approval loaded."
          detail="Run the portal goal above — the agent stages an ADEK eSIS approval and the mock form fills field by field."
        />
      )}
    </div>
  );
}
