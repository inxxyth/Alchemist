// The plan card: what Alan said it would do, and what actually ran.
//
// Simple mode shows the plan summary and one line per step. Expert mode opens
// the full tool trace. The card is a read of persisted run rows: it never
// invents a step, a status or a tool name.

import type { MessageKey } from "../../lib/branding";
import { planRows, type ChatRun } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";

const STATUS_KEYS: Record<string, MessageKey> = {
  EXECUTED: "planDone",
  PROPOSED: "planDone",
  PENDING: "planPending",
  RUNNING: "planRunning",
  SKIPPED: "planSkipped",
  ERROR: "planFailed",
  REFUSED: "planFailed",
  REJECTED: "planFailed",
};

function statusTone(status: string): string {
  switch (status) {
    case "EXECUTED":
    case "PROPOSED":
      return "good";
    case "ERROR":
    case "REFUSED":
    case "REJECTED":
      return "critical";
    case "RUNNING":
      return "warning";
    default:
      return "neutral";
  }
}

function ExpertTrace({ run }: { run: ChatRun | null | undefined }) {
  const { t } = useLocale();
  const steps = Array.isArray(run?.steps) ? run.steps : [];
  return (
    <div className="alan-plan-trace" data-testid="alan-plan-trace">
      <h4>{t("expertTraceHeading")}</h4>
      {steps.length === 0 ? (
        <p className="muted">{t("expertTraceEmpty")}</p>
      ) : (
        <ol>
          {steps.map((step, index) => (
            <li key={`${step.step_no ?? index}-${step.phase ?? "step"}`}>
              <span className="alan-plan-trace-phase">
                {step.phase ?? "STEP"}
              </span>
              <code>{step.tool ?? "—"}</code>
              <span className={`badge badge-${statusTone(String(step.status))}`}>
                {step.status ?? "PENDING"}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

export function PlanCard({
  run,
  expert,
}: {
  run: ChatRun | null | undefined;
  expert: boolean;
}) {
  const { t } = useLocale();
  const rows = planRows(run);
  if (rows.length === 0) return null;
  const done = rows.filter(
    (row) => row.status === "EXECUTED" || row.status === "PROPOSED",
  ).length;
  const running = run?.status === "PLANNING" || run?.status === "RUNNING";
  return (
    <details
      className="alan-plan-card"
      data-testid="alan-plan"
      open={expert || running}
    >
      <summary>
        <span>{t("planHeading")}</span>
        <span className="muted">
          {t("planSummary", { done, total: rows.length })}
        </span>
      </summary>
      <ol className="alan-plan-list">
        {rows.map((row) => (
          <li key={`${row.step}-${row.tool}`} data-status={row.status}>
            <span className="alan-plan-index">{row.step}</span>
            <span className="alan-plan-tool">
              <strong>{row.tool}</strong>
              {expert && row.why ? (
                <span className="muted">{row.why}</span>
              ) : null}
            </span>
            <span className={`badge badge-${statusTone(row.status)}`}>
              {t(STATUS_KEYS[row.status] ?? "planPending")}
            </span>
          </li>
        ))}
      </ol>
      {expert ? <ExpertTrace run={run} /> : null}
    </details>
  );
}
