import {
  formatDateTime,
  formatMetricValue,
  plainAutonomy,
  plainCitation,
  plainConfidence,
  plainDataset,
  plainDestination,
  plainDriverLabel,
  plainDqTitle,
  plainGrade,
  plainModelName,
  plainRole,
  plainSeverity,
  plainStepName,
  plainText,
  plainToolKind,
  plainToolStatus,
} from "../plain";
import type {
  ActionProposal,
  InvestigationArtifact,
  PlannerMeta,
  WorkspaceMessage,
} from "../types";

export function CitationChips({ citations }: { citations: Record<string, string>[] }) {
  if (citations.length === 0) return null;
  return (
    <div className="ent-msg-chips" aria-label="Policy basis">
      {citations.map((citation) => (
        <span
          className="ent-chip is-policy"
          key={`${citation.source ?? ""}-${citation.revision ?? ""}-${citation.clause_id ?? ""}`}
          data-clause-id={citation.clause_id}
        >
          {plainCitation(
            String(citation.source ?? ""),
            String(citation.clause_id ?? ""),
            String(citation.effective_date ?? ""),
          )}
        </span>
      ))}
    </div>
  );
}

export function TraceBlock({
  traces = [],
  recordCount = 0,
  steps = [],
  plannerMeta,
}: {
  traces?: WorkspaceMessage["tool_trace"];
  recordCount?: number;
  steps?: string[];
  plannerMeta?: PlannerMeta;
}) {
  const workSteps =
    steps.length > 0
      ? steps
      : traces.map(
          (trace) =>
            `${plainStepName(trace.tool_name)} · ${plainToolKind(trace.kind)} · ${plainToolStatus(
              trace.status,
            )}`,
        );
  const model = plannerMeta?.used_model ?? plannerMeta?.model;
  return (
    <details className="ent-trace">
      <summary>
        How Alan worked
        {workSteps.length > 0
          ? ` · ${workSteps.length} ${workSteps.length === 1 ? "step" : "steps"}`
          : ""}
      </summary>
      <div className="ent-trace-body">
        {model ? (
          <p>
            Planned with AI using {plainModelName(model)} and checked against the school
            records. No student personal details were sent to the model.
          </p>
        ) : null}
        {recordCount > 0 ? (
          <p>
            This answer draws on {recordCount} school{" "}
            {recordCount === 1 ? "record" : "records"}. Every figure above is linked to those
            records, and no student personal details are shown.
          </p>
        ) : null}
        {workSteps.length > 0 ? (
          <ul>
            {workSteps.map((step, idx) => (
              <li key={`${step}-${idx}`}>{step}</li>
            ))}
          </ul>
        ) : null}
      </div>
    </details>
  );
}

export function AnswerActions({
  actions,
  title = "What you can do next",
}: {
  actions: ActionProposal[];
  title?: string;
}) {
  if (actions.length === 0) return null;
  return (
    <section className="ent-answer-block">
      <h4 className="ent-answer-block-title">{title}</h4>
      <div className="ent-answer-actions">
        {actions.map((action) => (
          <article
            key={action.action_id}
            className="ent-answer-action"
            data-action-type={action.action_type}
          >
            <div className="ent-answer-action-head">
              <h5>{plainText(action.title)}</h5>
              <span className="ent-proposed-tag">Proposed</span>
            </div>
            <p>{plainText(action.rationale)}</p>
            <p className="ent-answer-action-meta">
              <span>{plainRole(action.owner_role)}</span>
              <span>{action.effort}</span>
              <span>{plainDestination(action.destination)}</span>
            </p>
            <p className="ent-answer-action-note">{plainAutonomy(action.autonomy_level)}.</p>
            <p className="ent-gate-note">
              Nothing is sent or changed until a named staff member approves it.
            </p>
          </article>
        ))}
      </div>
    </section>
  );
}

export function AnswerApprovalList({
  artifact,
  approvalIds,
}: {
  artifact: InvestigationArtifact;
  approvalIds: string[];
}) {
  if (approvalIds.length === 0) return null;
  return (
    <section className="ent-answer-block">
      <h4 className="ent-answer-block-title">Waiting for approval</h4>
      <div className="ent-approval-list">
        {approvalIds.map((approvalId, index) => {
          const action = artifact.actions[index];
          return (
            <article
              className="ent-approval-card"
              key={approvalId}
              data-approval-card={approvalId}
            >
              <span className="ent-approval-tag">Needs a named person</span>
              <h5>{action ? plainText(action.title) : "A prepared action"}</h5>
              <p>
                {action ? `${plainRole(action.owner_role)} reviews this first. ` : ""}
                Nothing is sent or changed until a named staff member approves or rejects it.
              </p>
            </article>
          );
        })}
      </div>
    </section>
  );
}

export interface AnswerViewProps {
  artifact: InvestigationArtifact;
  createdAt?: string;
  citations?: Record<string, string>[];
  evidenceCount?: number;
  toolTrace?: WorkspaceMessage["tool_trace"];
  approvalIds?: string[];
  followUps?: string[];
  interpretation?: string;
  steps?: string[];
  plannerMeta?: PlannerMeta;
  showAlanLabel?: boolean;
  onFollowUp?: (text: string) => void;
  onOpenCanvas?: () => void;
  canvasOpen?: boolean;
}

export function AnswerView({
  artifact,
  createdAt,
  citations = [],
  evidenceCount,
  toolTrace = [],
  approvalIds = [],
  followUps = [],
  interpretation,
  steps = [],
  plannerMeta,
  showAlanLabel = true,
  onFollowUp,
  onOpenCanvas,
  canvasOpen = false,
}: AnswerViewProps) {
  const kpiDec = artifact.decompositions.find((item) => item.kind === "kpi_tiles");
  const barsDec = artifact.decompositions.find((item) => item.kind === "driver_bars");
  const tiles = kpiDec?.data.tiles ?? [];
  const bars = barsDec?.data.bars ?? [];

  const lead = plainText(artifact.findings[0]?.text);
  const remainingFindings = artifact.findings.slice(1).map((finding) => plainText(finding.text));

  const visibleBars = bars.filter((bar) => !bar.suppressed && typeof bar.value === "number");
  const biggestChange = [...visibleBars].sort(
    (a, b) => Math.abs(Number(b.value)) - Math.abs(Number(a.value)),
  )[0];
  const maxAbs = Math.max(1, ...visibleBars.map((bar) => Math.abs(Number(bar.value))));
  const driverSentence =
    biggestChange && Number(biggestChange.value) < 0
      ? `Most of the drop is in ${plainDriverLabel(biggestChange.label)} (${formatMetricValue(
          Number(biggestChange.value),
          "percentage_points",
        )}).`
      : biggestChange
        ? `The largest change is in ${plainDriverLabel(biggestChange.label)}.`
        : "";
  const model = plannerMeta?.used_model ?? plannerMeta?.model;

  return (
    <>
      <div className="ent-answer-head">
        {showAlanLabel ? <span className="ent-msg-label">Alan</span> : null}
        {createdAt ? <span className="ent-answer-when">{formatDateTime(createdAt)}</span> : null}
        {model ? (
          <span className="ent-ai-chip" data-planner-model={model}>
            Planned with AI · {plainModelName(model)}
          </span>
        ) : null}
      </div>

      {interpretation ? (
        <p className="ent-answer-interpretation">
          <span className="ent-interpretation-label">How Alan read this:</span> {interpretation}
        </p>
      ) : null}

      <p className="ent-answer-lead">{lead}</p>
      {driverSentence && !lead.includes(plainDriverLabel(biggestChange?.label ?? "")) ? (
        <p className="ent-answer-sub">{driverSentence}</p>
      ) : null}

      {tiles.length > 0 ? (
        <div className="ent-answer-kpis" aria-label="Key numbers">
          {tiles.map((tile, index) => (
            <article
              className={
                index === tiles.length - 1 && typeof tile.value === "number" && tile.value < 0
                  ? "ent-answer-kpi is-change is-down"
                  : index === tiles.length - 1
                    ? "ent-answer-kpi is-change"
                    : "ent-answer-kpi"
              }
              key={tile.label}
              data-evidence-id={tile.evidence_id ?? undefined}
            >
              <span className="ent-answer-kpi-label">{plainText(tile.label)}</span>
              <strong className="ent-answer-kpi-value">
                {formatMetricValue(tile.value, tile.unit)}
              </strong>
            </article>
          ))}
        </div>
      ) : null}

      {bars.length > 0 ? (
        <section className="ent-answer-block">
          <h4 className="ent-answer-block-title">Where the change happened</h4>
          <ul className="ent-driver-bars">
            {bars.map((bar) => {
              const isSuppressed = Boolean(bar.suppressed);
              const width =
                !isSuppressed && typeof bar.value === "number"
                  ? Math.max(3, Math.min(100, (Math.abs(bar.value) / maxAbs) * 100))
                  : 0;
              const isTop = biggestChange && bar.label === biggestChange.label;
              const isNegative = typeof bar.value === "number" && bar.value < 0;
              return (
                <li
                  key={bar.label}
                  className={isTop ? "ent-driver-row is-top" : "ent-driver-row"}
                  data-suppressed={isSuppressed ? "true" : "false"}
                >
                  <div className="ent-driver-row-top">
                    <span className="ent-driver-name">{plainDriverLabel(bar.label)}</span>
                    {isSuppressed ? (
                      <span className="ent-driver-hidden">
                        Hidden — small group, to protect privacy
                      </span>
                    ) : (
                      <span
                        className={isNegative ? "ent-driver-value is-down" : "ent-driver-value"}
                      >
                        {formatMetricValue(bar.value, "percentage_points")}
                      </span>
                    )}
                  </div>
                  {isSuppressed ? null : (
                    <span className="ent-driver-track" aria-hidden="true">
                      <span
                        className={isNegative ? "ent-driver-fill is-down" : "ent-driver-fill"}
                        style={{ width: `${width}%` }}
                      />
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {remainingFindings.length > 0 ? (
        <section className="ent-answer-block">
          <h4 className="ent-answer-block-title">What supports this</h4>
          <ul className="ent-answer-bullets">
            {remainingFindings.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </section>
      ) : null}

      {artifact.hypotheses.length > 0 ? (
        <section className="ent-answer-block">
          <h4 className="ent-answer-block-title">What might explain it</h4>
          <ol className="ent-explanations">
            {artifact.hypotheses.map((hypothesis) => (
              <li
                className="ent-explanation"
                key={hypothesis.rank}
                data-evidence-grade={hypothesis.evidence_grade}
              >
                <span className="ent-explanation-rank">{hypothesis.rank}</span>
                <div className="ent-explanation-main">
                  <h5>{plainText(hypothesis.statement)}</h5>
                  <p>{plainText(hypothesis.rationale)}</p>
                  <div className="ent-explanation-tags">
                    <span className={`ent-grade grade-${hypothesis.evidence_grade.toLowerCase()}`}>
                      {plainGrade(hypothesis.evidence_grade)}
                    </span>
                    <span className="ent-confidence">{plainConfidence(hypothesis.confidence)}</span>
                  </div>
                </div>
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {artifact.data_quality.length > 0 ? (
        <section className="ent-answer-block">
          <h4 className="ent-answer-block-title">Check these records first</h4>
          <ul className="ent-answer-dq">
            {artifact.data_quality.map((finding) => (
              <li
                key={`${finding.code}-${finding.dataset}-${finding.message}`}
                className={`ent-answer-dq-item sev-${finding.severity}`}
                data-dq-code={finding.code}
              >
                <div className="ent-answer-dq-head">
                  <strong>{plainDqTitle(finding.code)}</strong>
                  <span className="ent-sev-pill">{plainSeverity(finding.severity)}</span>
                </div>
                <p>
                  <span className="ent-dq-dataset">{plainDataset(finding.dataset)}</span>{" "}
                  {plainText(finding.message)}
                </p>
                <p className="ent-dq-fix">To fix: {plainText(finding.remediation)}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <AnswerActions actions={artifact.actions} />
      <AnswerApprovalList artifact={artifact} approvalIds={approvalIds} />

      {citations.length > 0 ? (
        <div className="ent-policy-basis">
          <span className="ent-policy-label">Policy basis</span>
          <CitationChips citations={citations} />
        </div>
      ) : null}

      <TraceBlock
        traces={toolTrace}
        recordCount={evidenceCount ?? artifact.evidence_ledger.length}
        steps={steps}
        plannerMeta={plannerMeta}
      />

      {followUps.length > 0 ? (
        <div className="ent-followups">
          {followUps.map((followUp) =>
            onFollowUp ? (
              <button
                type="button"
                className="ent-followup"
                key={followUp}
                onClick={() => onFollowUp(followUp)}
              >
                {followUp}
              </button>
            ) : (
              <span className="ent-followup" key={followUp}>
                {followUp}
              </span>
            ),
          )}
        </div>
      ) : null}

      {onOpenCanvas ? (
        <div className="ent-answer-actions-row">
          <button type="button" className="ent-open-canvas-btn" onClick={onOpenCanvas}>
            {canvasOpen ? "Hide everything Alan checked" : "Open everything Alan checked"}
          </button>
        </div>
      ) : null}
    </>
  );
}
