import {
  plainActor,
  plainAutonomy,
  plainDeterministicCheck,
  plainEvalCheck,
  plainGuardrail,
  plainSkillStepName,
  plainStatus,
  plainText,
  plainTrigger,
} from "../plain";
import type { SkillDraftSummary } from "../types";

export function SkillLibrary({
  drafts,
  onCreateSkill,
}: {
  drafts: SkillDraftSummary[];
  onCreateSkill?: () => void;
}) {
  return (
    <section className="enterprise-skill-library">
      <header className="ent-view-head ent-library-head">
        <div className="ent-view-head-main">
          <div className="ent-eyebrow">Skill Library</div>
          <h2>Skill Library</h2>
          <p>
            Skills start as drafts. A person checks each one — and its safety tests pass — before
            anything becomes active or runs on a schedule.
          </p>
        </div>
        <button type="button" className="ent-primary-btn" onClick={onCreateSkill}>
          + New skill
        </button>
      </header>

      {drafts.length === 0 ? (
        <div className="enterprise-section">
          <p>No skill drafts yet. Start a conversation and ask Alan to draft a skill.</p>
        </div>
      ) : (
        <ul className="ent-skill-list">
          {drafts.map((draft) => {
            const description =
              draft.description ??
              "A review-only skill draft created from this conversation.";
            const guardrails = draft.guardrails ?? [];
            const evalCases = draft.eval_cases ?? [];
            const deterministicChecks = draft.deterministic_checks ?? [];
            return (
              <li
                className="ent-skill-card"
                key={draft.skill_id}
                data-skill-status={draft.status}
                data-skill-id={draft.skill_id}
              >
                <div className="ent-skill-top">
                  <div>
                    <h3>{draft.name}</h3>
                    <p className="ent-skill-desc">
                      Version {draft.version} · {plainText(description)}
                    </p>
                  </div>
                  <span className="ent-skill-status">
                    {draft.draft_only ? "Draft" : plainStatus(draft.status)}
                  </span>
                </div>

                <div className="ent-skill-meta">
                  <div className="ent-skill-meta-item">
                    <span className="ent-skill-meta-label">What it can do alone</span>
                    <span className="ent-skill-meta-value">{plainAutonomy(draft.autonomy_ceiling)}</span>
                  </div>
                  <div className="ent-skill-meta-item">
                    <span className="ent-skill-meta-label">Active</span>
                    <span className="ent-skill-meta-value">{draft.activated ? "Yes" : "No"}</span>
                  </div>
                  <div className="ent-skill-meta-item">
                    <span className="ent-skill-meta-label">Runs on a schedule</span>
                    <span className="ent-skill-meta-value">{draft.scheduled ? "Yes" : "No"}</span>
                  </div>
                  <div className="ent-skill-meta-item">
                    <span className="ent-skill-meta-label">Prepared by</span>
                    <span className="ent-skill-meta-value">{plainActor(draft.owner_actor_id)}</span>
                  </div>
                </div>

                <div>
                  <h4 className="ent-skill-section-title">
                    What this skill would do · {draft.steps.length}{" "}
                    {draft.steps.length === 1 ? "step" : "steps"}
                  </h4>
                  <ol className="ent-step-list">
                    {draft.steps.map((step, index) => (
                      <li
                        key={`${step.tool_name}-${index}`}
                        data-tool-name={step.tool_name}
                        data-step-kind={step.kind}
                      >
                        <span className="ent-step-num">{index + 1}</span>
                        <span>
                          <span className="ent-step-tool">{plainSkillStepName(step.tool_name)}</span>
                          {step.purpose ? (
                            <span className="ent-step-purpose"> — {plainText(step.purpose)}</span>
                          ) : null}
                        </span>
                      </li>
                    ))}
                  </ol>
                </div>

                <details className="ent-skill-details">
                  <summary>Safeguards, review checks and history</summary>
                  <div className="ent-pill-row" style={{ marginTop: 10 }}>
                    {draft.draft_only ? <span className="ent-pill is-guard">Draft only</span> : null}
                    {draft.provenance ? <span className="ent-pill">History attached</span> : null}
                    {(draft.triggers ?? []).map((trigger) => (
                      <span className="ent-pill" key={trigger}>
                        {plainTrigger(trigger)}
                      </span>
                    ))}
                  </div>
                  <ul>
                    {guardrails.map((guardrail) => (
                      <li key={guardrail}>{plainGuardrail(guardrail)}</li>
                    ))}
                    {deterministicChecks.length > 0 ? (
                      <li>
                        Built-in checks:{" "}
                        {deterministicChecks.map(plainDeterministicCheck).join("; ")}.
                      </li>
                    ) : null}
                    {evalCases.length > 0 ? (
                      <li>
                        Before activation: {evalCases.map((item) => plainEvalCheck(item.check)).join("; ")}.
                      </li>
                    ) : null}
                    <li>Nothing is sent, changed, activated or scheduled from this screen.</li>
                  </ul>
                </details>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
