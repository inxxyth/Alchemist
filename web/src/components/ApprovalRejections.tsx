// What a human rejected, and why. The approval inbox only lists pending work,
// so this panel is where a rejection is still visible: the note the reviewer
// typed, the workflow memory chip that carries it, and — for a user with a
// domain propose/approve scope — a button that stages the action again.
//
// Re-staging creates a pending row and nothing else. It never sends, approves
// or executes; the API refuses the call for anyone without the scope, and the
// button is hidden from them here.

import { useState } from "react";
import { api } from "../api/client";
import type { RejectedAction } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { canRestage } from "../lib/branding";
import { formatTimestamp, humanize, truncate } from "../lib/format";
import { useAsync } from "../lib/useAsync";
import { EmptyState, ErrorState, Loading, StatusBadge } from "./Ui";

function MemoryChip({ action }: { action: RejectedAction }) {
  const memory = action.rejection?.memory;
  if (!memory) return null;
  return (
    <span className="memory-chip" data-testid="rejection-memory">
      <span className="memory-chip-kind">{memory.scope ?? "workflow"}</span>
      <span className="memory-chip-key">{memory.key ?? ""}</span>
      {memory.source ? (
        <span className="memory-chip-meta">{memory.source}</span>
      ) : null}
      {typeof memory.confidence === "number" ? (
        <span className="memory-chip-meta">
          confidence {memory.confidence.toFixed(2)}
        </span>
      ) : null}
    </span>
  );
}

export function ApprovalRejections({
  refreshToken = 0,
  onChanged,
}: {
  refreshToken?: number;
  onChanged?: () => void;
}) {
  const { user } = useAuth();
  // Re-staging is a propose action, never an approve: anyone with a domain
  // propose/approve key can stage a fresh pending row; the backend decides
  // whether the domain matches the rejected action.
  const canRestageAction = canRestage(user);
  const [nonce, setNonce] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const { data, error, loading } = useAsync(
    () => api.rejectedApprovals(12),
    [nonce, refreshToken],
  );

  async function restage(action: RejectedAction) {
    setBusy(action.action_id);
    setMessage(null);
    try {
      const result = await api.restageApproval(
        action.action_id,
        action.rejection?.note ?? action.rejection_reason ?? "",
      );
      setMessage(result.message);
      setNonce((value) => value + 1);
      onChanged?.();
    } catch (problem) {
      setMessage(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusy(null);
    }
  }

  if (loading) return <Loading label="Loading rejected actions…" />;
  if (error) {
    return (
      <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} />
    );
  }
  if (!data || data.count === 0) {
    return (
      <EmptyState
        title="Nothing has been rejected."
        detail="A rejection appears here with the reviewer's note, so it can be re-staged later."
      />
    );
  }

  return (
    <div className="rejection-list">
      {message ? (
        <p className="inline-message" role="status">
          {message}
        </p>
      ) : null}
      <ul className="rejection-items">
        {data.rejected_actions.map((action) => (
          <li key={action.action_id} className="rejection-item">
            <header className="rejection-item-head">
              <span>
                <StatusBadge tone="serious">
                  {humanize(String(action.action ?? "Action"))}
                </StatusBadge>
                <span className="muted"> {action.action_id}</span>
              </span>
              <span className="muted">
                Rejected {formatTimestamp(String(action.rejected_at ?? ""))}
              </span>
            </header>
            <p className="rejection-note" data-testid="rejection-note">
              {action.rejection?.note ?? action.rejection_reason ?? "No reason recorded."}
            </p>
            <div className="rejection-item-foot">
              <MemoryChip action={action} />
              {action.rejection?.restaged_as?.length ? (
                <span className="muted">
                  Already re-staged as {action.rejection.restaged_as.join(", ")}
                </span>
              ) : canRestageAction ? (
                <button
                  type="button"
                  className="btn btn-ghost"
                  data-testid="approval-restage"
                  disabled={busy === action.action_id}
                  onClick={() => void restage(action)}
                  title={truncate(
                    action.rejection?.note ?? "",
                    120,
                  )}
                >
                  {busy === action.action_id
                    ? "Re-staging…"
                    : "Re-stage with this note"}
                </button>
              ) : (
                <span className="muted">
                  Re-staging needs a domain propose or approve key.
                </span>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
