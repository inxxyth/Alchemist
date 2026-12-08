// Collapsible goal rail. It is a list, not a dashboard: active work first,
// then recent work, with a clear stopped/attention state.

import {
  goalStatusLabel,
  goalStatusTone,
  shortGoal,
  type AgentGoal,
  type AgentHome,
} from "../../lib/agentHome";
import { useLocale } from "../LocaleProvider";

export function GoalRail({
  home,
  activeGoalId,
  onOpen,
  onNew,
}: {
  home: AgentHome | null;
  activeGoalId: string | null;
  onOpen: (goal: AgentGoal) => void;
  onNew: () => void;
}) {
  const { t } = useLocale();
  const goals = home
    ? [...home.active_goals, ...home.waiting_goals, ...home.recent_goals]
        .filter(
          (goal, index, all) =>
            all.findIndex((item) => item.goal_id === goal.goal_id) === index,
        )
        .slice(0, 12)
    : [];

  return (
    <aside className="alan-goal-rail" aria-label={t("agentGoals")}>
      <div className="alan-goal-rail-head">
        <strong>{t("agentRecent")}</strong>
        <button type="button" className="alan-agent-icon-button" onClick={onNew}>
          +
        </button>
      </div>
      {goals.length === 0 ? (
        <p className="alan-goal-rail-empty">{t("agentNoGoals")}</p>
      ) : (
        <ul>
          {goals.map((goal) => (
            <li key={goal.goal_id}>
              <button
                type="button"
                className={
                  activeGoalId === goal.goal_id ? "active" : undefined
                }
                onClick={() => onOpen(goal)}
              >
                <span className={`alan-goal-dot alan-goal-dot-${goalStatusTone(goal.status)}`} />
                <span className="alan-goal-rail-copy">
                  <span>{shortGoal(goal.goal_text, 54)}</span>
                  <small>{goalStatusLabel(goal.status)}</small>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
