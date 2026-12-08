// The activity threadline is Alan's signature progress surface: a quiet
// vertical timeline of the current plan and the tools that have actually run.
// It reads persisted run/goal rows and never invents a step or a status.

import type { ChatRun } from "../../lib/chat";
import {
  goalStatusLabel,
  goalStatusTone,
  type AgentGoal,
  type AgentPlanTask,
} from "../../lib/agentHome";
import { useLocale } from "../LocaleProvider";

function taskRows(run: ChatRun | null, goal: AgentGoal | null): AgentPlanTask[] {
  const planned = goal?.current_plan ?? [];
  if (planned.length > 0) return planned;
  return (run?.plan ?? []).map((step, index) => ({
    id: String(step.step ?? index + 1),
    title: step.why ?? step.tool ?? `Task ${index + 1}`,
    status: index === 0 ? "active" : "pending",
    step: step.step ?? index + 1,
  }));
}

function statusLabel(status: string | undefined): string {
  switch (status) {
    case "completed":
    case "EXECUTED":
    case "PROPOSED":
      return "Done";
    case "active":
    case "RUNNING":
      return "Now";
    case "blocked":
    case "ERROR":
    case "REJECTED":
    case "REFUSED":
      return "Blocked";
    case "skipped":
    case "SKIPPED":
      return "Skipped";
    default:
      return "Next";
  }
}

export function ActivityThreadline({
  run,
  goal,
  expert = false,
}: {
  run: ChatRun | null;
  goal: AgentGoal | null;
  expert?: boolean;
}) {
  const { t } = useLocale();
  const tasks = taskRows(run, goal);
  const steps = run?.steps ?? [];
  if (tasks.length === 0 && steps.length === 0) return null;
  const status = goal?.status ?? (run?.status as AgentGoal["status"] | undefined);
  const tone = status ? goalStatusTone(status) : "neutral";

  return (
    <section className="alan-threadline" data-testid="agent-threadline">
      <header className="alan-threadline-head">
        <span className={`alan-threadline-dot alan-threadline-dot-${tone}`} />
        <strong>
          {status ? goalStatusLabel(status) : t("agentActivity")}
        </strong>
        {goal?.plan_version && goal.plan_version > 1 ? (
          <span className="alan-threadline-version">Plan v{goal.plan_version}</span>
        ) : null}
      </header>
      <ol className="alan-threadline-list">
        {tasks.map((task, index) => {
          const taskStatus = String(task.status ?? "pending");
          return (
            <li
              key={`${task.id ?? index}-${index}`}
              data-status={taskStatus}
              className={`alan-threadline-item alan-threadline-${taskStatus}`}
            >
              <span className="alan-threadline-node" aria-hidden="true">
                {taskStatus === "completed" ? "✓" : taskStatus === "active" ? "●" : "○"}
              </span>
              <span className="alan-threadline-copy">
                <span className="alan-threadline-title">
                  {task.title ?? task.why ?? `Task ${index + 1}`}
                </span>
                <span className="alan-threadline-status">
                  {statusLabel(taskStatus)}
                </span>
              </span>
            </li>
          );
        })}
        {expert
          ? steps.map((step) => (
              <li
                key={`${step.step_no ?? "step"}-${step.phase ?? "phase"}`}
                className="alan-threadline-tool"
                data-status={step.status}
              >
                <span className="alan-threadline-node" aria-hidden="true">
                  {step.status === "EXECUTED" ? "✓" : "·"}
                </span>
                <span>
                  <code>{step.tool ?? step.phase ?? "step"}</code>
                  <span className="muted"> {step.status ?? "PENDING"}</span>
                </span>
              </li>
            ))
          : null}
      </ol>
    </section>
  );
}
