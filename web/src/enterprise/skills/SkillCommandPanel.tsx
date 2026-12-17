import type {
  SkillCommandPayload,
  SkillSummary,
  SkillValidation,
} from "../types";

const CHECK_LABELS: Record<string, string> = {
  only_read_propose_tools: "Read and propose tools only",
  requires_gate_approval: "Named-human Gate approval required",
  output_has_citations: "Evidence citations required",
  permission_subset_owner: "Permissions stay within owner scope",
  no_secrets_pii: "No secrets or personal data",
  injection_clean: "No injection or hidden text",
  dry_run_only: "Dry-run supported",
};

const STATUS_LABELS: Record<string, string> = {
  suggested: "Suggested",
  draft: "Draft",
  shadow: "Shadow",
  active: "Active",
  deprecated: "Deprecated",
  archived: "Archived",
};

function plainCheck(check: string): string {
  return CHECK_LABELS[check] ?? check.replace(/_/g, " ");
}

function plainScanFinding(finding: string): string {
  if (finding === "pii_pattern_detected") {
    return "Personal or sensitive data pattern found";
  }
  if (finding.startsWith("secret_pattern")) {
    return "Secret or API key pattern found";
  }
  if (finding.startsWith("instruction_pattern")) {
    return "Untrusted instruction text found";
  }
  if (finding === "invisible_unicode") {
    return "Hidden or invisible characters found";
  }
  return finding.replace(/_/g, " ");
}

function SecuritySummary({ validation }: { validation: SkillValidation }) {
  const evals = validation.eval_results ?? [];
  const passed = evals.filter((item) => item.passed).length;
  const scanClean = (validation.scan_findings ?? []).length === 0;
  return (
    <div className="ent-skill-checks">
      <span
        className={
          scanClean ? "ent-skill-check is-pass" : "ent-skill-check is-fail"
        }
      >
        Security scan: {scanClean ? "passed" : "failed"}
      </span>
      {evals.length > 0 ? (
        <span
          className={
            passed === evals.length
              ? "ent-skill-check is-pass"
              : "ent-skill-check is-fail"
          }
        >
          Evals: {passed}/{evals.length} passed
        </span>
      ) : (
        <span className="ent-skill-check is-fail">Evals: none declared</span>
      )}
      {!scanClean ? (
        <ul className="ent-skill-issues">
          {validation.scan_findings.map((finding) => (
            <li key={finding}>{plainScanFinding(finding)}</li>
          ))}
        </ul>
      ) : null}
      {validation.errors.length > 0 ? (
        <ul className="ent-skill-issues">
          {validation.errors.map((error) => (
            <li key={error}>{error}</li>
          ))}
        </ul>
      ) : null}
      {evals.length > 0 ? (
        <ul className="ent-skill-eval-list">
          {evals.map((item) => (
            <li key={item.case_id} data-eval-passed={item.passed ? "true" : "false"}>
              <span>{item.passed ? "✓" : "✕"}</span>{" "}
              {plainCheck(item.check)}
            </li>
          ))}
        </ul>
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
  const statusLabel = STATUS_LABELS[skill.status] ?? skill.status;
  const runAction = () => {
    if (!onRunCommand || disabled) return;
    if (skill.active) {
      onRunCommand(skill.invoke_command);
    } else if (skill.ready_to_activate) {
      onRunCommand(skill.activate_command);
    } else {
      onRunCommand(skill.info_command);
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
        <div>
          <span
            className={
              skill.active
                ? "ent-skill-status is-active"
                : "ent-skill-status"
            }
          >
            {statusLabel}
          </span>
          {skill.protected_core ? (
            <span className="ent-skill-status is-core">Core</span>
          ) : null}
        </div>
        <code className="ent-skill-command">
          {skill.active ? skill.slash_command : skill.activate_command}
        </code>
      </div>
      <h4>{skill.name}</h4>
      <p>{skill.description}</p>
      <div className="ent-skill-meta">
        <span>{skill.skill_id}</span>
        <span>v{skill.version}</span>
        <span>Ceiling {skill.autonomy_ceiling}</span>
      </div>
      <SecuritySummary validation={skill.validation} />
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
                ? "Run security tests & activate"
                : "Inspect issues"}
          </button>
        ) : null}
        {onRunCommand && skill.active ? (
          <button
            type="button"
            className="ent-secondary-btn"
            disabled={disabled}
            onClick={() => onRunCommand(skill.info_command)}
          >
            Details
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
  const list = payload.skills && payload.skills.length > 0
    ? payload.skills
    : payload.skill
      ? [payload.skill]
      : [];
  const active = list.filter((item) => item.active).length;
  const drafts = list.filter((item) => !item.active).length;
  return (
    <section
      className="ent-skill-panel"
      data-skill-panel-kind={payload.kind}
      aria-label="Skills"
    >
      <div className="ent-skill-panel-head">
        <div>
          <span className="ent-eyebrow">Skills</span>
          <p>{payload.message}</p>
        </div>
        {list.length > 0 ? (
          <span className="ent-skill-summary">
            {active} active · {drafts} draft{drafts === 1 ? "" : "s"}
          </span>
        ) : null}
      </div>
      {payload.refusal ? (
        <p className="ent-skill-refusal-note">
          Nothing was activated or run. Review the issue below, fix it, and try again.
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
