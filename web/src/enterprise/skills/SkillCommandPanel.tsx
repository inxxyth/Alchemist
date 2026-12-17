import type {
  SkillCommandPayload,
  SkillSummary,
  SkillValidation,
} from "../types";
import {
  plainSkillCanDo,
  plainSkillCheck,
  plainSkillHeadline,
  plainSkillScanFinding,
  plainSkillStatus,
} from "./plainSkills";

function SkillChecks({ validation }: { validation: SkillValidation }) {
  const evals = validation.eval_results ?? [];
  const passed = evals.filter((item) => item.passed).length;
  const scanClean = (validation.scan_findings ?? []).length === 0;
  const issues = [
    ...(validation.scan_findings ?? []).map(plainSkillScanFinding),
    ...(validation.errors ?? []),
  ];
  return (
    <div className="ent-skill-checks">
      <div className="ent-skill-check-row">
        <span
          className={
            scanClean ? "ent-skill-check is-pass" : "ent-skill-check is-fail"
          }
        >
          Safety check: {scanClean ? "passed" : "failed"}
        </span>
        {evals.length > 0 ? (
          <span
            className={
              passed === evals.length
                ? "ent-skill-check is-pass"
                : "ent-skill-check is-fail"
            }
          >
            Practice checks: {passed} of {evals.length} passed
          </span>
        ) : (
          <span className="ent-skill-check is-fail">No practice checks yet</span>
        )}
      </div>
      {issues.length > 0 ? (
        <ul className="ent-skill-issues">
          {issues.map((issue) => (
            <li key={issue}>{issue}</li>
          ))}
        </ul>
      ) : null}
      {evals.length > 0 ? (
        <details className="ent-skill-checks-details">
          <summary>See what was checked</summary>
          <ul className="ent-skill-eval-list">
            {evals.map((item) => (
              <li key={item.case_id} data-eval-passed={item.passed ? "true" : "false"}>
                <span>{item.passed ? "✓" : "✕"}</span> {plainSkillCheck(item.check)}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

function SkillCard({
  skill,
  mode,
  onRunCommand,
  onUseCommand,
  disabled,
}: {
  skill: SkillSummary;
  mode: "ask" | "work";
  onRunCommand?: (command: string) => void;
  onUseCommand?: (skill: SkillSummary, mode: "ask" | "work") => void;
  disabled?: boolean;
}) {
  const runAction = () => {
    if (!onRunCommand || disabled) return;
    if (skill.active) {
      onRunCommand(skill.invoke_command);
    } else {
      onRunCommand(skill.activate_command);
    }
  };
  return (
    <article
      className="ent-skill-card"
      data-skill-id={skill.skill_id}
      data-skill-status={skill.status}
      data-skill-active={skill.active ? "true" : "false"}
    >
      <div className="ent-skill-card-head">
        <div className="ent-skill-pills">
          <span
            className={
              skill.active ? "ent-skill-status is-active" : "ent-skill-status"
            }
          >
            {plainSkillStatus(skill)}
          </span>
          {skill.protected_core ? (
            <span className="ent-skill-status is-core">Built in</span>
          ) : null}
        </div>
      </div>
      <h4>{skill.name}</h4>
      <p>{skill.description}</p>
      <div className="ent-skill-meta">
        <span>Can do on its own: {plainSkillCanDo(skill)}</span>
      </div>
      <SkillChecks validation={skill.validation} />
      <div className="ent-skill-actions">
        {skill.active && onUseCommand ? (
          <>
            <button
              type="button"
              className="ent-primary-btn ent-skill-run"
              disabled={disabled}
              onClick={() => onUseCommand(skill, "ask")}
            >
              Use in Ask
            </button>
            <button
              type="button"
              className="ent-primary-btn ent-skill-run"
              disabled={disabled}
              onClick={() => onUseCommand(skill, "work")}
            >
              Use in Work
            </button>
          </>
        ) : onRunCommand ? (
          <button
            type="button"
            className="ent-primary-btn ent-skill-run"
            disabled={disabled}
            onClick={runAction}
          >
            {skill.active
              ? `Use in ${mode === "work" ? "Work" : "Ask"}`
              : skill.ready_to_activate
                ? "Turn on"
                : "Check again"}
          </button>
        ) : null}
      </div>
    </article>
  );
}

export function SkillCommandPanel({
  payload,
  mode,
  onRunCommand,
  onUseCommand,
  disabled,
}: {
  payload: SkillCommandPayload;
  mode: "ask" | "work";
  onRunCommand?: (command: string) => void;
  onUseCommand?: (skill: SkillSummary, mode: "ask" | "work") => void;
  disabled?: boolean;
}) {
  const list =
    payload.skills && payload.skills.length > 0
      ? payload.skills
      : payload.skill
        ? [payload.skill]
        : [];
  const activeCount = list.filter((item) => item.active).length;
  const waitingCount = list.length - activeCount;
  const headline = plainSkillHeadline(payload);
  return (
    <section
      className="ent-skill-panel"
      data-skill-panel-kind={payload.kind}
      aria-label="Skills"
    >
      <div className="ent-skill-panel-head">
        <div>
          <span className="ent-eyebrow">Skills</span>
          <p>{headline}</p>
        </div>
      </div>
      {list.length > 1 ? (
        <div className="ent-skill-stats" aria-label="Skills summary">
          <div className="ent-skill-stat">
            <strong>{list.length}</strong>
            <span>available</span>
          </div>
          <div className="ent-skill-stat is-on">
            <strong>{activeCount}</strong>
            <span>on</span>
          </div>
          <div className="ent-skill-stat is-waiting">
            <strong>{waitingCount}</strong>
            <span>waiting for review</span>
          </div>
        </div>
      ) : null}
      {payload.refusal ? (
        <p className="ent-skill-refusal-note">
          Nothing was turned on or run. Fix the issue below and try again.
        </p>
      ) : null}
      {list.length > 0 ? (
        <div className="ent-skill-grid">
          {list.map((skill) => (
            <SkillCard
              key={skill.skill_id}
              skill={skill}
              mode={mode}
              onRunCommand={onRunCommand}
              onUseCommand={onUseCommand}
              disabled={disabled}
            />
          ))}
        </div>
      ) : null}
    </section>
  );
}
