// Parallel specialist activity for one turn.
//
// The rows are child ``agent_runs`` returned by the chat API. Only the child
// run id, agent name, status and step count are exposed; a child's goal text
// stays server-side. No control here can approve, write or send.

import { runStatusTone, subagentsOf, type ChatRun } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";

export function SubagentActivity({
  run,
}: {
  run: ChatRun | null | undefined;
}) {
  const { t } = useLocale();
  const agents = subagentsOf(run);
  if (agents.length === 0) return null;
  return (
    <section
      className="alan-subagents"
      data-testid="alan-subagents"
      aria-label={t("subagentsHeading")}
    >
      <h3>{t("subagentsHeading")}</h3>
      <ul>
        {agents.map((agent) => (
          <li key={agent.run_id} data-status={agent.status ?? "PENDING"}>
            <span className={`alan-dot alan-dot-${runStatusTone(agent.status)}`} />
            <strong>{agent.agent_name ?? "specialist"}</strong>
            <span className={`badge badge-${runStatusTone(agent.status)}`}>
              {agent.status ?? "PENDING"}
            </span>
            <span className="muted">
              {t("subagentSteps", { count: Number(agent.steps_used ?? 0) })}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
