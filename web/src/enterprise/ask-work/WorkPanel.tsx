import { useEffect, useRef, useState } from "react";

import { AnswerView } from "../answer/AnswerView";
import { fetchWorkConnectors, runWork } from "../api/askWork";
import { RefusalNotice } from "../canvas/InvestigationCanvas";
import { plainModelName, plainStatus, plainText } from "../plain";
import { SkillCommandPanel } from "../skills/SkillCommandPanel";
import { SkillPalette, SkillUsedBadge, useSkillPalette } from "../skills/SkillPalette";
import type {
  ApprovalItem,
  HistoryItem,
  InvestigationArtifact,
  WorkConnectorsResponse,
  WorkResponse,
} from "../types";

interface WorkLogItem {
  id: string;
  goal: string;
  response: WorkResponse;
  clarifyAnswers?: Record<string, string>;
}

const FALLBACK_EXAMPLES = [
  "Prepare an attendance follow-up circular for the families of the most affected section.",
  "Draft a Teams message to staff about this week's attendance follow-up.",
  "Create an internal task for the attendance officer to check the most affected section.",
];

export function WorkPanel({
  onOpenApprovals,
  approvalItems,
  preset,
  onApprovalsChanged,
  onPresetApplied,
}: {
  onOpenApprovals?: (approvalId?: string) => void;
  approvalItems?: Record<string, ApprovalItem>;
  preset?: { goal: string; nonce: number } | null;
  onApprovalsChanged?: () => void;
  onPresetApplied?: () => void;
}) {
  const [connectorsData, setConnectorsData] = useState<WorkConnectorsResponse | null>(null);
  const [connectorsError, setConnectorsError] = useState(false);
  const [goal, setGoal] = useState("");
  const [items, setItems] = useState<WorkLogItem[]>([]);
  const [turns, setTurns] = useState<HistoryItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failedGoal, setFailedGoal] = useState<string | null>(null);
  const idRef = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!preset?.goal) return;
    setGoal(preset.goal);
    onPresetApplied?.();
  }, [preset?.nonce]);

  useEffect(() => {
    let alive = true;
    fetchWorkConnectors()
      .then((data) => {
        if (alive) setConnectorsData(data);
      })
      .catch(() => {
        if (alive) setConnectorsError(true);
      });
    return () => {
      alive = false;
    };
  }, []);

  const examples =
    connectorsData?.examples && connectorsData.examples.length > 0
      ? connectorsData.examples
      : FALLBACK_EXAMPLES;

  const submitGoal = (text: string, explicitHistory?: HistoryItem[]) => {
    const trimmed = text.trim();
    if (!trimmed || loading) return;
    const history = (explicitHistory ?? turns).slice(-10);
    setLoading(true);
    setError(null);
    setFailedGoal(null);
    idRef.current += 1;
    const itemId = `work-${idRef.current}`;
    runWork(trimmed, history)
      .then((response) => {
        setItems((current) => [...current, { id: itemId, goal: trimmed, response }]);
        setTurns((current) => [
          ...current,
          { role: "user", content: trimmed },
          {
            role: "assistant",
            content:
              response.message ||
              (response.status === "clarify"
                ? "Asked for one more detail."
                : "Prepared the work for approval."),
          },
        ]);
        setGoal("");
        setLoading(false);
        if ((response.actions ?? []).length > 0) onApprovalsChanged?.();
      })
      .catch((err: unknown) => {
        setLoading(false);
        setFailedGoal(trimmed);
        setError(
          err instanceof Error && err.message
            ? err.message
            : "Alan couldn't prepare that work just now. Please try again.",
        );
      });
  };

  const skillPalette = useSkillPalette({
    value: goal,
    setValue: setGoal,
    inputRef,
    disabled: loading,
    onSubmit: (text) => submitGoal(text),
  });

  const toggleWorkClarify = (itemId: string, questionIndex: number, choice: string) => {
    setItems((current) =>
      current.map((item) => {
        if (item.id !== itemId) return item;
        const key = String(questionIndex);
        const next = { ...(item.clarifyAnswers ?? {}) };
        if (next[key] === choice) delete next[key];
        else next[key] = choice;
        return { ...item, clarifyAnswers: next };
      }),
    );
  };

  const submitWorkClarify = (item: WorkLogItem) => {
    if (loading) return;
    const questions = item.response.questions ?? [];
    const answers = item.clarifyAnswers ?? {};
    if (!questions.length) return;
    if (!questions.every((_, index) => Boolean(answers[String(index)]))) return;
    const reply = questions
      .map((question, index) => `${question.prompt} ${answers[String(index)]}`)
      .join("\n");
    submitGoal(reply);
  };

  const renderSuggestionButtons = (suggestions: string[]) => {
    if (suggestions.length === 0) return null;
    return (
      <div className="ent-clarify-group">
        <span className="ent-clarify-label">You can reply with</span>
        <div className="ent-chip-row">
          {suggestions.map((suggestion) => (
            <button
              type="button"
              className="ent-choice-chip"
              key={suggestion}
              disabled={loading}
              onClick={() => submitGoal(suggestion)}
            >
              {suggestion}
            </button>
          ))}
        </div>
      </div>
    );
  };

  const renderWorkResponse = (item: WorkLogItem) => {
    const response = item.response;
    const model = response.planner?.used_model ?? response.planner?.model;
    const results = response.results ?? [];
    const artifacts = results.filter(
      (result) => result.kind === "artifact" && result.artifact,
    ) as { kind: "artifact"; artifact: InvestigationArtifact; scope_summary: string }[];
    const refusalResults = results.filter(
      (result) => result.kind === "refusal" && result.refusal,
    );
    const skillPanel = response.skill_command ? (
      response.skill_command.invoked ||
      response.skill_command.kind === "skill_invoked" ? (
        <SkillUsedBadge
          name={response.skill_command.skill?.name ?? "Approved skill"}
        />
      ) : (
        <SkillCommandPanel
          payload={response.skill_command}
          mode="work"
          onRunCommand={(command) => submitGoal(command)}
          disabled={loading}
        />
      )
    ) : null;

    if (response.status === "clarify") {
      const questions = response.questions ?? [];
      if (questions.length > 0) {
        const answers = item.clarifyAnswers ?? {};
        const answeredCount = questions.filter((_, index) =>
          Boolean(answers[String(index)]),
        ).length;
        const allAnswered = questions.every((_, index) =>
          Boolean(answers[String(index)]),
        );
        return (
          <article className="ent-clarify-card ent-work-clarify" aria-live="polite">
            <div className="ent-answer-head">
              <span className="ent-msg-label">Alan</span>
              {model ? (
                <span className="ent-ai-chip" data-planner-model={model}>
                  Planned with AI · {plainModelName(model)}
                </span>
              ) : null}
            </div>
            <h3>{plainText(response.message)}</h3>
            <p className="ent-clarify-hint">
              Choose one answer for each question below, then continue once so Alan can prepare
              the work with all your choices together.
            </p>
            <div className="ent-clarify-groups">
              {questions.map((question, index) => {
                const selected = answers[String(index)];
                return (
                  <div className="ent-clarify-group" key={`${item.id}-q-${index}`}>
                    <span className="ent-clarify-label">
                      {plainText(question.prompt)}
                      {selected ? (
                        <span className="ent-clarify-chosen"> · chosen</span>
                      ) : null}
                    </span>
                    <div className="ent-chip-row">
                      {question.choices.map((choice) => (
                        <button
                          type="button"
                          className={
                            selected === choice
                              ? "ent-choice-chip is-selected"
                              : "ent-choice-chip"
                          }
                          key={choice}
                          aria-pressed={selected === choice}
                          onClick={() => toggleWorkClarify(item.id, index, choice)}
                        >
                          {choice}
                        </button>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="ent-clarify-foot">
              <span className="ent-clarify-count">
                {answeredCount} of {questions.length} chosen
              </span>
              <button
                type="button"
                className="ent-primary-btn"
                disabled={!allAnswered || loading}
                onClick={() => submitWorkClarify(item)}
              >
                Continue with these choices
              </button>
            </div>
          </article>
        );
      }
      return (
        <article className="ent-clarify-card ent-work-clarify" aria-live="polite">
          <div className="ent-answer-head">
            <span className="ent-msg-label">Alan</span>
            {model ? (
              <span className="ent-ai-chip" data-planner-model={model}>
                Planned with AI · {plainModelName(model)}
              </span>
            ) : null}
          </div>
          <h3>{plainText(response.message)}</h3>
          {renderSuggestionButtons(
            (response.suggestions && response.suggestions.length > 0
              ? response.suggestions
              : examples
            ).slice(0, 4),
          )}
        </article>
      );
    }

    if (response.status === "refusal") {
      return (
        <div className="ent-work-refusal">
          <div className="ent-answer-head">
            <span className="ent-msg-label">Alan</span>
            {model ? (
              <span className="ent-ai-chip" data-planner-model={model}>
                Planned with AI · {plainModelName(model)}
              </span>
            ) : null}
          </div>
          <RefusalNotice
            refusal={
              response.refusal ?? {
                code: "NO_EVIDENCE",
                message: response.message,
              }
            }
          />
          {skillPanel}
          {renderSuggestionButtons(
            (response.suggestions && response.suggestions.length > 0
              ? response.suggestions
              : examples
            ).slice(0, 4),
          )}
        </div>
      );
    }

    const actions = response.actions ?? [];
    const anyPendingAction = actions.some((action) => {
      const live = approvalItems?.[action.approval_id];
      return (live?.status ?? action.status) === "PENDING_HUMAN_APPROVAL";
    });

    return (
      <>
        <div className="ent-answer-head">
          <span className="ent-msg-label">Alan</span>
          {model ? (
            <span className="ent-ai-chip" data-planner-model={model}>
              Planned with AI · {plainModelName(model)}
            </span>
          ) : null}
        </div>
        <div className="ent-result-scope ent-work-goal">
          <span className="ent-result-scope-label">Goal</span>
          <span>{plainText(item.goal)}</span>
        </div>
        <p className="ent-answer-prose">{plainText(response.message)}</p>
        {skillPanel}

        {(response.steps ?? []).length > 0 ? (
          <section className="ent-answer-block">
            <h4 className="ent-answer-block-title">What Alan did</h4>
            <ol className="ent-work-plan-steps">
              {(response.steps ?? []).map((step, index) => (
                <li key={`${item.id}-step-${index}`}>{plainText(step)}</li>
              ))}
            </ol>
          </section>
        ) : null}

        {actions.length > 0 ? (
          <section className="ent-answer-block">
            <h4 className="ent-answer-block-title">
              {anyPendingAction
                ? "Waiting for a named person to approve"
                : "Prepared actions"}
            </h4>
            <div className="ent-work-actions">
              {actions.map((action) => {
                const live = approvalItems?.[action.approval_id];
                const status = live?.status ?? action.status;
                const deferred = live?.deferred ?? false;
                const pending = status === "PENDING_HUMAN_APPROVAL";
                const statusLabel = pending
                  ? deferred
                    ? "Kept for later"
                    : plainStatus(status)
                  : plainStatus(status);
                const reason = live?.decision_reason?.trim() ?? "";
                return (
                  <article
                    className="ent-work-action-card"
                    key={action.approval_id}
                    data-approval-id={action.approval_id}
                    data-action-type={action.action_type}
                    data-approval-status={status}
                    data-deferred={deferred ? "true" : "false"}
                  >
                    <div className="ent-work-action-head">
                      <span className="ent-approval-tag">{statusLabel}</span>
                      <span className="ent-proposed-tag">{action.label}</span>
                    </div>
                    <h5>{plainText(action.title)}</h5>
                    <p>{plainText(action.rationale)}</p>
                    <p className="ent-answer-action-meta">
                      <span>{action.channel_label}</span>
                      <span>For: {plainText(action.audience)}</span>
                      {action.evidence_count > 0 ? (
                        <span>{action.evidence_count} records linked</span>
                      ) : null}
                    </p>
                    {action.subject ? (
                      <p className="ent-work-subject">
                        <strong>Subject:</strong> {plainText(action.subject)}
                      </p>
                    ) : null}
                    <pre className="ent-work-draft-body">{action.body}</pre>
                    {pending ? (
                      <p className="ent-gate-note">
                        {deferred
                          ? "Kept for later — not waiting on a decision today. Nothing has been sent or changed."
                          : "Nothing has been sent or changed. A named member of staff must approve this action before it can happen. Preview only — live delivery is not connected yet."}
                      </p>
                    ) : status === "APPROVED" ? (
                      <div className="ent-decision-record is-approved">
                        <strong>Approved</strong>
                        <p>
                          Your decision is recorded and this action will not be asked for
                          approval again. Preview only — live delivery is not connected.
                        </p>
                      </div>
                    ) : status === "REJECTED" ? (
                      <div className="ent-decision-record is-rejected">
                        <strong>Rejected — closed, nothing will run</strong>
                        {reason ? <p>Reason: {plainText(reason)}</p> : null}
                        <p>
                          Nothing was sent or changed, and this action will not be asked for
                          approval again. Prepare a revised draft in Work if needed.
                        </p>
                      </div>
                    ) : (
                      <p className="ent-gate-note">
                        This action is closed and will not run. Prepare a new request if it is
                        still needed.
                      </p>
                    )}
                    {onOpenApprovals ? (
                      <div className="ent-work-action-links">
                        <button
                          type="button"
                          className="ent-secondary-btn"
                          onClick={() => onOpenApprovals(action.approval_id)}
                        >
                          {pending ? "Open in approval inbox" : "View decision in approval inbox"}
                        </button>
                      </div>
                    ) : null}
                  </article>
                );
              })}
            </div>
          </section>
        ) : null}

        {artifacts.length > 0 || refusalResults.length > 0 ? (
          <details className="ent-work-evidence">
            <summary>
              Evidence behind this work · {artifacts.length}{" "}
              {artifacts.length === 1 ? "investigation" : "investigations"}
            </summary>
            <div className="ent-work-evidence-list">
              {artifacts.map((result, index) => (
                <div className="ent-work-evidence-item" key={`${item.id}-evidence-${index}`}>
                  <div className="ent-result-scope">
                    <span className="ent-result-scope-label">Scope</span>
                    <span>{result.scope_summary}</span>
                  </div>
                  <AnswerView
                    artifact={result.artifact}
                    createdAt={result.artifact.as_of}
                    plannerMeta={response.planner}
                    showAlanLabel={false}
                  />
                </div>
              ))}
              {refusalResults.map((result, index) =>
                result.refusal ? (
                  <RefusalNotice
                    key={`${item.id}-evidence-refusal-${index}`}
                    refusal={result.refusal}
                  />
                ) : null,
              )}
            </div>
          </details>
        ) : null}

        {(response.follow_ups ?? []).length > 0 ? (
          <div className="ent-followups">
            <span className="ent-followups-label">Next</span>
            {(response.follow_ups ?? []).map((followUp) => (
              <button
                type="button"
                className="ent-followup"
                key={followUp}
                disabled={loading}
                onClick={() => submitGoal(followUp)}
              >
                {followUp}
              </button>
            ))}
          </div>
        ) : null}
      </>
    );
  };

  return (
    <div className="ent-work-workspace">
      <section className="ent-investigate-panel ent-work-prompt">
        <form className="ent-investigate-form" onSubmit={skillPalette.handleSubmit}>
          <label className="ent-sr-only" htmlFor="ent-work-goal">
            What work do you want to delegate?
          </label>
          <div className="ent-investigate-input-wrap">
            <span className="ent-investigate-spark" aria-hidden="true">
              ✦
            </span>
            <input
              ref={inputRef}
              id="ent-work-goal"
              className="ent-investigate-input"
              value={goal}
              onChange={(event) => skillPalette.handleChange(event.target.value)}
              onKeyDown={skillPalette.handleKeyDown}
              placeholder="Tell Alan what work to get done… or type /skills"
              role="combobox"
              aria-expanded={skillPalette.open}
              aria-controls="ent-work-skill-palette"
              aria-autocomplete="list"
              aria-activedescendant={
                skillPalette.open && skillPalette.skills[skillPalette.highlight]
                  ? `ent-work-skill-palette-${skillPalette.skills[skillPalette.highlight].skill_id}`
                  : undefined
              }
              disabled={loading}
              autoComplete="off"
            />
            <button
              type="submit"
              className="ent-investigate-submit"
              disabled={!goal.trim() || loading}
            >
              {loading ? "Working…" : "Delegate work"}
            </button>
          </div>
        </form>
        <SkillPalette
          id="ent-work-skill-palette"
          open={skillPalette.open}
          skills={skillPalette.skills}
          activeIndex={skillPalette.highlight}
          loading={skillPalette.loading}
          busy={skillPalette.busy}
          error={skillPalette.error}
          notice={skillPalette.notice}
          onHover={skillPalette.setHighlight}
          onSelect={skillPalette.selectSkill}
        />
        <div className="ent-example-row">
          <span className="ent-example-label">Try a goal</span>
          <div className="ent-chip-row">
            <button
              type="button"
              className="ent-skill-quick-btn"
              disabled={loading || skillPalette.busy}
              onClick={skillPalette.openPalette}
            >
              /skills
            </button>
            {examples.slice(0, 4).map((example) => (
              <button
                type="button"
                className="ent-example-chip"
                key={example}
                disabled={loading}
                onClick={() => submitGoal(example)}
              >
                {example}
              </button>
            ))}
          </div>
        </div>
      </section>

      <div className="enterprise-workspace-grid">
        <div className="enterprise-thread ent-work-thread">
          {items.length === 0 && !loading && !error ? (
            <div className="ent-work-intro">
              <h3>Delegate a goal. Alan handles the steps.</h3>
              <p>
                Describe what you want to get done in plain English. Alan works out the steps,
                checks the connected school records, prepares drafts and stages every action
                for a named person to approve.
              </p>
              <div className="ent-topic-grid">
                <article className="ent-topic-card">
                  <div className="ent-topic-top">
                    <span className="ent-topic-mark" aria-hidden="true">
                      1
                    </span>
                    <h3>Research</h3>
                  </div>
                  <p>
                    Alan can run grounded attendance or assessment investigations first when
                    the work needs verified facts.
                  </p>
                </article>
                <article className="ent-topic-card">
                  <div className="ent-topic-top">
                    <span className="ent-topic-mark" aria-hidden="true">
                      2
                    </span>
                    <h3>Prepare</h3>
                  </div>
                  <p>
                    Alan drafts parent emails, circulars, Teams messages, Google Classroom posts
                    and internal tasks for review.
                  </p>
                </article>
                <article className="ent-topic-card">
                  <div className="ent-topic-top">
                    <span className="ent-topic-mark" aria-hidden="true">
                      3
                    </span>
                    <h3>Approve &amp; execute</h3>
                  </div>
                  <p>
                    Every action waits for a named staff member to approve. Nothing is sent or
                    changed without that approval — and in this preview, delivery is not connected
                    yet.
                  </p>
                </article>
              </div>
            </div>
          ) : null}

          {items.map((item) => (
            <article
              className="ent-work-result"
              key={item.id}
              data-work-status={item.response.status}
            >
              {renderWorkResponse(item)}
            </article>
          ))}

          {loading ? (
            <section className="ent-investigate-loading" aria-live="polite" aria-busy="true">
              <span className="ent-thinking-dots" aria-hidden="true">
                <span />
                <span />
                <span />
              </span>
              <div>
                <strong>Alan is planning and preparing the work</strong>
                <p>
                  Checking connected systems and school records, drafting the work and staging
                  anything external for named-person approval.
                </p>
              </div>
            </section>
          ) : null}

          {error ? (
            <section className="ent-error-card ent-inline-error" role="alert">
              <h3>That work couldn't start</h3>
              <p>{error}</p>
              {failedGoal ? (
                <button
                  type="button"
                  className="ent-secondary-btn"
                  onClick={() => submitGoal(failedGoal)}
                >
                  Try again
                </button>
              ) : null}
            </section>
          ) : null}
        </div>

        <aside className="enterprise-outputs-sources ent-work-aside">
          <div>
            <h3>Connected systems</h3>
            <p className="ent-work-aside-note">
              Preview connectors · approval-gated · nothing is sent from this preview.
            </p>
            <ul className="ent-connector-list">
              {(connectorsData?.connectors ?? []).map((connector) => (
                <li
                  className="ent-connector-card"
                  key={connector.id}
                  data-connector-id={connector.id}
                >
                  <div className="ent-connector-top">
                    <span className="ent-source-kind">{connector.kind}</span>
                    <span className="ent-preview-pill">Preview</span>
                  </div>
                  <strong>{connector.name}</strong>
                  <span className="ent-connector-caps">
                    {connector.capabilities.slice(0, 3).join(" · ")}
                  </span>
                  <span className="ent-source-meta">
                    {connector.requires_named_human_approval
                      ? "Named-person approval required"
                      : "Approval-gated"}
                    {connector.live_delivery ? "" : " · not live in preview"}
                  </span>
                </li>
              ))}
            </ul>
            {connectorsError ? (
              <p className="ent-work-aside-note">
                The connected-system list isn't available right now.
              </p>
            ) : null}
          </div>
          <div>
            <h3>How Work runs</h3>
            <ol className="ent-work-guide">
              <li>You describe the goal in plain English.</li>
              <li>Alan plans the steps and researches the connected records.</li>
              <li>Alan prepares drafts and stages each action for approval.</li>
              <li>A named staff member approves before anything is sent or changed.</li>
            </ol>
          </div>
        </aside>
      </div>
    </div>
  );
}
