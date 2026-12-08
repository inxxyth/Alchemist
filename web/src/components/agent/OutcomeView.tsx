// Structured, evidence-referenced outcome for a finished agent run.
//
// The backend verifies this shape before a run can succeed (`agent/result.py`
// and `agent/grounding.py`). The view never invents a count, evidence id or
// recommendation: an empty section is omitted, and a finding without evidence
// ids is shown with an explicit honesty note.

import { useId } from "react";
import type { AgentOutcome } from "../../lib/agentHome";

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

function StringList({
  id,
  title,
  items,
  tone,
}: {
  id: string;
  title: string;
  items: string[];
  tone?: "warning";
}) {
  if (items.length === 0) return null;
  return (
    <section
      className={`alan-outcome-section${tone ? ` alan-outcome-${tone}` : ""}`}
      aria-labelledby={id}
    >
      <h3 id={id}>{title}</h3>
      <ul>
        {items.map((item, index) => (
          <li key={`${id}-${index}`}>{item}</li>
        ))}
      </ul>
    </section>
  );
}

export function OutcomeView({
  outcome,
  status,
}: {
  outcome?: AgentOutcome | null;
  status?: string | null;
}) {
  const prefix = useId().replace(/:/g, "");
  if (!outcome || typeof outcome !== "object") return null;

  const findings = (outcome.findings ?? []).filter(
    (finding) => finding && typeof finding.text === "string" && finding.text.trim(),
  );
  const interpretations = (outcome.interpretations ?? []).filter(Boolean);
  const recommendations = (outcome.recommendations ?? []).filter(Boolean);
  const assumptions = (outcome.assumptions ?? []).filter(Boolean);
  const gaps = (outcome.gaps ?? []).filter(Boolean);
  const followUps = (outcome.follow_ups ?? []).filter(Boolean);
  const hasFiles = Array.isArray(outcome.artifact_ids);
  const hasProposals = Array.isArray(outcome.proposal_ids);
  const files = hasFiles ? outcome.artifact_ids ?? [] : [];
  const proposals = hasProposals ? outcome.proposal_ids ?? [] : [];
  const hasAnySection =
    findings.length > 0 ||
    interpretations.length > 0 ||
    recommendations.length > 0 ||
    assumptions.length > 0 ||
    gaps.length > 0 ||
    followUps.length > 0;
  if (!hasAnySection && !hasFiles && !hasProposals) return null;

  return (
    <section
      className="alan-outcome"
      data-testid="agent-outcome"
      aria-label="Structured outcome"
    >
      {outcome.completion === "partial" ? (
        <p className="alan-outcome-completion" data-completion="partial">
          Partial result{status && status !== "SUCCEEDED" ? ` · ${status}` : ""}
        </p>
      ) : null}

      {findings.length > 0 ? (
        <section
          className="alan-outcome-section"
          aria-labelledby={`${prefix}-findings`}
        >
          <h3 id={`${prefix}-findings`}>Findings</h3>
          <ol>
            {findings.map((finding, index) => {
              const refs = (finding.evidence_ids ?? []).filter(
                (ref): ref is string => typeof ref === "string" && ref.trim().length > 0,
              );
              return (
                <li key={`${prefix}-finding-${index}`}>
                  <p>{finding.text}</p>
                  {refs.length > 0 ? (
                    <p className="alan-outcome-evidence">
                      Evidence: <code>{refs.join(", ")}</code>
                    </p>
                  ) : (
                    <p className="alan-outcome-evidence alan-outcome-warning">
                      No evidence reference was returned for this finding.
                    </p>
                  )}
                </li>
              );
            })}
          </ol>
        </section>
      ) : null}

      <StringList
        id={`${prefix}-interpretations`}
        title="Interpretation"
        items={interpretations as string[]}
      />
      <StringList
        id={`${prefix}-recommendations`}
        title="Recommended next steps"
        items={recommendations as string[]}
      />
      <StringList
        id={`${prefix}-assumptions`}
        title="Assumptions"
        items={assumptions as string[]}
      />
      <StringList
        id={`${prefix}-gaps`}
        title="Evidence gaps"
        items={gaps as string[]}
        tone="warning"
      />
      <StringList
        id={`${prefix}-follow-ups`}
        title="Follow-ups"
        items={followUps as string[]}
      />

      {hasFiles || hasProposals ? (
        <div className="alan-outcome-handoff">
          <p>
            {plural(files.length, "file", "files")} prepared ·{" "}
            {plural(proposals.length, "proposal", "proposals")} staged.
          </p>
          <p className="alan-outcome-note">
            Nothing was sent and no school record was changed.
          </p>
        </div>
      ) : null}
    </section>
  );
}
