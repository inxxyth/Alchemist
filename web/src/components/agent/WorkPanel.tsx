// Work panel: activity, files, evidence and proposals for a goal. It is a
// drawer/list, not a second dashboard, and it only renders persisted answers,
// artifact/proposal ids and evidence references. Empty means empty; the panel
// never invents a count or a file name.

import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { approvalHref } from "../../lib/agent";
import type { AgentOutcome, AgentEvent, AgentGoal } from "../../lib/agentHome";
import type { ChatMessage, ChatRun } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";
import { EvidenceRail } from "../chat/EvidenceRail";
import { InlineArtifacts } from "../chat/InlineArtifacts";
import { ActivityThreadline } from "./ActivityThreadline";

type PanelTab = "activity" | "files" | "evidence" | "proposals";

function payloadString(event: AgentEvent, key: string): string | null {
  const value = event.payload?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function uniqueStrings(values: Array<string | null>): string[] {
  return Array.from(new Set(values.filter((value): value is string => Boolean(value))));
}

export function WorkPanel({
  open,
  onClose,
  run,
  goal,
  events,
  outcome,
  lastAnswer,
}: {
  open: boolean;
  onClose: () => void;
  run: ChatRun | null;
  goal: AgentGoal | null;
  events: AgentEvent[];
  outcome?: AgentOutcome | null;
  lastAnswer: ChatMessage | null;
}) {
  const { t } = useLocale();
  const [tab, setTab] = useState<PanelTab>("activity");
  const closeRef = useRef<HTMLButtonElement | null>(null);

  // Restore focus to the trigger when the drawer closes; a dialog that drops
  // focus on the body strands keyboard users.
  useEffect(() => {
    if (!open) return undefined;
    const previous = typeof document !== "undefined"
      ? (document.activeElement as HTMLElement | null)
      : null;
    closeRef.current?.focus();
    return () => {
      previous?.focus?.();
    };
  }, [open]);

  const artifactIds = useMemo(
    () =>
      uniqueStrings([
        ...events
          .filter((event) => event.type === "artifact.ready")
          .map((event) => payloadString(event, "artifact_id")),
        ...(outcome?.artifact_ids ?? []),
      ]),
    [events, outcome],
  );
  const proposalIds = useMemo(
    () =>
      uniqueStrings([
        ...events
          .filter((event) => event.type === "proposal.staged")
          .map((event) => payloadString(event, "approval_id")),
        ...(outcome?.proposal_ids ?? []),
      ]),
    [events, outcome],
  );
  const evidenceIds = useMemo(
    () =>
      uniqueStrings([
        ...events.flatMap((event) =>
          (event.evidence_refs ?? []).map((ref) =>
            typeof ref === "string"
              ? ref
              : typeof ref === "object" && ref && "id" in ref
                ? String((ref as { id?: unknown }).id ?? "")
                : null,
          ),
        ),
        ...(outcome?.findings ?? []).flatMap(
          (finding) => finding.evidence_ids ?? [],
        ),
      ]),
    [events, outcome],
  );

  if (!open) return null;
  const labels: Record<PanelTab, string> = {
    activity: t("agentActivity"),
    files: t("agentFiles"),
    evidence: t("agentEvidence"),
    proposals: "Proposals",
  };
  return (
    <div className="alan-drawer-backdrop" role="presentation" onClick={onClose}>
      <aside
        className="alan-drawer alan-work-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={t("agentActivity")}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="alan-drawer-head">
          <div>
            <h2>{t("agentActiveWork")}</h2>
            <p className="muted">
              {goal?.plan_version ? `Plan v${goal.plan_version}` : t("agentActivity")}
            </p>
          </div>
          <button
            ref={closeRef}
            type="button"
            className="alan-agent-icon-button"
            aria-label="Close"
            onClick={onClose}
          >
            ×
          </button>
        </header>
        <div className="alan-work-tabs" role="tablist" aria-label={t("agentActivity")}>
          {(Object.keys(labels) as PanelTab[]).map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={tab === item}
              className={tab === item ? "active" : ""}
              onClick={() => setTab(item)}
            >
              {labels[item]}
            </button>
          ))}
        </div>
        <div className="alan-work-panel-body">
          {tab === "activity" ? (
            <>
              <ActivityThreadline run={run} goal={goal} expert />
              {goal?.waiting_reason ? (
                <p className="alan-agent-waiting" role="status">
                  {goal.waiting_reason}
                </p>
              ) : null}
              {events.length > 0 ? (
                <ol className="alan-work-events">
                  {events.slice(-20).map((event) => (
                    <li key={event.seq} data-event-type={event.type}>
                      <span>{event.type.replaceAll(".", " ")}</span>
                      <small>{event.summary}</small>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="muted">No live goal events were returned yet.</p>
              )}
            </>
          ) : null}
          {tab === "files" ? (
            <>
              {artifactIds.length > 0 ? (
                <ul className="alan-work-ids">
                  {artifactIds.map((id) => (
                    <li key={id}>
                      <Link to="/artifacts">{id}</Link>
                      <small>Prepared work product</small>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted">No files returned for this goal.</p>
              )}
              <InlineArtifacts runId={lastAnswer?.run_id ?? run?.run_id ?? null} />
            </>
          ) : null}
          {tab === "evidence" ? (
            <>
              {evidenceIds.length > 0 ? (
                <ul className="alan-work-evidence" aria-label="Goal evidence">
                  {evidenceIds.map((id) => (
                    <li key={id}>
                      <code>{id}</code>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted">
                  No evidence references returned for this goal.
                </p>
              )}
              <EvidenceRail message={lastAnswer} />
            </>
          ) : null}
          {tab === "proposals" ? (
            proposalIds.length > 0 ? (
              <ul className="alan-work-ids">
                {proposalIds.map((id) => (
                  <li key={id}>
                    <Link to={approvalHref(id)}>Approval {id}</Link>
                    <small>Read-only link; Veylora cannot execute it.</small>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">No proposals staged for this goal.</p>
            )
          ) : null}
        </div>
      </aside>
    </div>
  );
}
