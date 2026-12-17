import { useEffect, useRef, useState } from "react";

import { AnswerView } from "../answer/AnswerView";
import { runAsk } from "../api/askWork";
import { RefusalNotice } from "../canvas/InvestigationCanvas";
import { formatDateTime, plainModelName, plainText } from "../plain";
import { SkillCommandPanel } from "../skills/SkillCommandPanel";
import { SkillPalette, SkillUsedBadge, useSkillPalette } from "../skills/SkillPalette";
import type {
  AskResponse,
  ClarifyOptions,
  HistoryItem,
  InvestigationArtifact,
  RefusalPayload,
  SkillCommandPayload,
  WorkspaceMessage,
  WorkspaceThread,
} from "../types";

interface AskArtifactEntry {
  artifact: InvestigationArtifact;
  scopeSummary: string;
  createdAt?: string;
}

interface ClarifyContext {
  question: string;
  history: HistoryItem[];
  clarifications: Record<string, string>;
}

interface AskMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  artifacts?: AskArtifactEntry[];
  refusals?: RefusalPayload[];
  clarify?: AskResponse;
  clarifyContext?: ClarifyContext;
  clarifySelections?: Record<string, string>;
  followUps?: string[];
  citations?: Record<string, string>[];
  approvalIds?: string[];
  fixtureTrace?: WorkspaceMessage["tool_trace"];
  plannerMeta?: AskResponse["planner"];
  skillCommand?: SkillCommandPayload | null;
  createdAt?: string;
}

function unique(values: string[]): string[] {
  return [...new Set(values)];
}

function seedMessages(
  thread: WorkspaceThread,
  artifact?: InvestigationArtifact,
): AskMessage[] {
  return thread.messages.map((message, index) => {
    if (message.role === "user") {
      return {
        id: message.message_id || `seed-user-${index}`,
        role: "user",
        content: message.content,
      };
    }
    const scopeSummary =
      artifact?.topic === "attendance" ? "Attendance review" : "Assessment review";
    return {
      id: message.message_id || `seed-assistant-${index}`,
      role: "assistant",
      content: plainText(message.content),
      artifacts: artifact
        ? [{ artifact, scopeSummary, createdAt: artifact.as_of }]
        : [],
      followUps: message.follow_ups,
      citations: message.citations,
      approvalIds: message.approval_ids,
      fixtureTrace: message.tool_trace,
      createdAt: message.created_at,
    };
  });
}

function buildHistory(messages: AskMessage[]): HistoryItem[] {
  return messages.slice(-10).map((message) => ({
    role: message.role,
    content:
      message.role === "user"
        ? message.content
        : message.content ||
          (message.artifacts && message.artifacts.length > 0
            ? `Answered with evidence from: ${message.artifacts[0].scopeSummary}.`
            : message.clarify?.message ?? "Asked for one more detail."),
  }));
}

function messageFromResponse(
  id: string,
  response: AskResponse,
  context: ClarifyContext,
): AskMessage {
  const results = response.results ?? [];
  const artifacts = results
    .filter((item) => item.kind === "artifact" && item.artifact)
    .map((item) => ({
      artifact: item.artifact as InvestigationArtifact,
      scopeSummary: item.scope_summary || item.artifact?.title || "Investigation",
      createdAt: item.artifact?.as_of,
    }));
  const refusalItems = results
    .filter((item) => item.kind === "refusal" && item.refusal)
    .map((item) => item.refusal as RefusalPayload);
  const topRefusal =
    response.status === "refusal"
      ? response.refusal ?? { code: "NO_EVIDENCE", message: response.message }
      : null;
  return {
    id,
    role: "assistant",
    content:
      response.status === "answer"
        ? plainText(response.answer || response.message)
        : "",
    artifacts,
    refusals: topRefusal ? [topRefusal] : refusalItems,
    clarify: response.status === "clarify" ? response : undefined,
    clarifyContext: context,
    followUps: response.follow_ups,
    plannerMeta: response.planner,
    skillCommand: response.skill_command ?? null,
  };
}

function ClarifyGroup({
  label,
  choices,
  selected,
  onPick,
}: {
  label: string;
  choices: { value: string; label: string }[];
  selected?: string;
  onPick: (value: string) => void;
}) {
  if (choices.length === 0) return null;
  return (
    <div className="ent-clarify-group">
      <span className="ent-clarify-label">
        {label}
        {selected ? <span className="ent-clarify-chosen"> · chosen</span> : null}
      </span>
      <div className="ent-chip-row">
        {choices.map((choice) => (
          <button
            type="button"
            className={
              selected === choice.value
                ? "ent-choice-chip is-selected"
                : "ent-choice-chip"
            }
            key={choice.value}
            aria-pressed={selected === choice.value}
            onClick={() => onPick(choice.value)}
          >
            {choice.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function AskPanel({
  thread,
  artifact,
  preset,
  onPresetApplied,
}: {
  thread: WorkspaceThread;
  artifact?: InvestigationArtifact;
  preset?: { question: string; nonce: number } | null;
  onPresetApplied?: () => void;
}) {
  const [messages, setMessages] = useState<AskMessage[]>(() =>
    seedMessages(thread, artifact),
  );
  const [question, setQuestion] = useState("");
  useEffect(() => {
    if (!preset?.question) return;
    setQuestion(preset.question);
    onPresetApplied?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset?.nonce]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);
  const idRef = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const nextId = (prefix: string) => {
    idRef.current += 1;
    return `${prefix}-${idRef.current}`;
  };

  const submitNew = (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || loading) return;
    const history = buildHistory(messages);
    const userId = nextId("user");
    const assistantId = nextId("assistant");
    setMessages((current) => [
      ...current,
      { id: userId, role: "user", content: trimmed },
    ]);
    setQuestion("");
    setLoading(true);
    setError(null);
    setFailedQuestion(null);
    runAsk(trimmed, history, {})
      .then((response) => {
        setMessages((current) => [
          ...current,
          messageFromResponse(assistantId, response, {
            question: trimmed,
            history,
            clarifications: {},
          }),
        ]);
        setLoading(false);
      })
      .catch((err: unknown) => {
        setLoading(false);
        setFailedQuestion(trimmed);
        setError(
          err instanceof Error && err.message
            ? err.message
            : "Alan couldn't research that just now. Please try again.",
        );
      });
  };

  const toggleClarifySelection = (
    messageId: string,
    key: string,
    value: string,
  ) => {
    setMessages((current) =>
      current.map((message) => {
        if (message.id !== messageId) return message;
        const existing = message.clarifySelections ?? {};
        const next = { ...existing };
        if (next[key] === value) {
          delete next[key];
        } else {
          next[key] = value;
        }
        return { ...message, clarifySelections: next };
      }),
    );
  };

  const submitClarify = (message: AskMessage) => {
    if (loading) return;
    const needs = message.clarify?.needs ?? [];
    const context: ClarifyContext = message.clarifyContext ?? {
      question: message.clarify?.question ?? "",
      history: [],
      clarifications: {},
    };
    const selections = {
      ...context.clarifications,
      ...(message.clarifySelections ?? {}),
    };
    const requiredNeeds = needs.length > 0 ? needs : ["topic"];
    if (!requiredNeeds.every((need) => Boolean(selections[need]))) return;
    setLoading(true);
    setError(null);
    setFailedQuestion(null);
    runAsk(context.question, context.history, selections)
      .then((response) => {
        const updated = messageFromResponse(message.id, response, {
          ...context,
          clarifications: selections,
        });
        setMessages((current) =>
          current.map((item) => (item.id === message.id ? updated : item)),
        );
        setLoading(false);
      })
      .catch((err: unknown) => {
        setLoading(false);
        setError(
          err instanceof Error && err.message
            ? err.message
            : "Alan couldn't continue that research just now.",
        );
      });
  };

  const skillPalette = useSkillPalette({
    value: question,
    setValue: setQuestion,
    inputRef,
    disabled: loading,
    onSubmit: (text) => submitNew(text),
  });

  const renderClarify = (message: AskMessage) => {
    const data = message.clarify;
    if (!data) return null;
    const options: ClarifyOptions = data.options ?? {};
    const needs = data.needs ?? [];
    const requiredNeeds = needs.length > 0 ? needs : ["topic"];
    const baseSelections = message.clarifyContext?.clarifications ?? {};
    const selections = {
      ...baseSelections,
      ...(message.clarifySelections ?? {}),
    };
    const chosenGrade = selections.grade;
    const sectionChoices =
      chosenGrade && options.sections_by_grade?.[chosenGrade]
        ? options.sections_by_grade[chosenGrade]
        : unique(Object.values(options.sections_by_grade ?? {}).flat());
    const subjectChoices =
      chosenGrade && options.subjects_by_grade?.[chosenGrade]
        ? options.subjects_by_grade[chosenGrade]
        : unique(Object.values(options.subjects_by_grade ?? {}).flat()).sort();
    const topicChoices = (options.topics ?? []).map((topic) => ({
      value: topic.id,
      label: topic.label,
    }));
    const answeredCount = requiredNeeds.filter((need) =>
      Boolean(selections[need]),
    ).length;
    const allAnswered = requiredNeeds.every((need) => Boolean(selections[need]));
    const toggle = (key: string, value: string) =>
      toggleClarifySelection(message.id, key, value);
    return (
      <div className="ent-clarify-card ent-clarify-inline" aria-live="polite">
        <h3>{plainText(data.message)}</h3>
        <p className="ent-clarify-hint">
          Choose every answer below, then continue once. Alan will pick up your question with
          all the choices together.
        </p>
        <div className="ent-clarify-groups">
          {requiredNeeds.includes("topic") ? (
            <ClarifyGroup
              label="Topic"
              choices={topicChoices}
              selected={selections.topic}
              onPick={(v) => toggle("topic", v)}
            />
          ) : null}
          {requiredNeeds.includes("grade") ? (
            <ClarifyGroup
              label="Grade"
              choices={(options.grades ?? []).map((grade) => ({
                value: grade,
                label: `Grade ${grade}`,
              }))}
              selected={selections.grade}
              onPick={(v) => toggle("grade", v)}
            />
          ) : null}
          {requiredNeeds.includes("subject") ? (
            <ClarifyGroup
              label="Subject"
              choices={subjectChoices.map((subject) => ({
                value: subject,
                label: subject,
              }))}
              selected={selections.subject}
              onPick={(v) => toggle("subject", v)}
            />
          ) : null}
          {requiredNeeds.includes("section") ? (
            <ClarifyGroup
              label="Section"
              choices={sectionChoices.map((section) => ({
                value: section,
                label: `Section ${section}`,
              }))}
              selected={selections.section}
              onPick={(v) => toggle("section", v)}
            />
          ) : null}
          {requiredNeeds.includes("period") ? (
            <ClarifyGroup
              label="Time period"
              choices={[
                { value: "full term", label: "Use the full term" },
                {
                  value: "compare first weeks with the latest weeks",
                  label: "Compare first weeks with the latest weeks",
                },
              ]}
              selected={selections.period}
              onPick={(v) => toggle("period", v)}
            />
          ) : null}
        </div>
        <div className="ent-clarify-foot">
          <span className="ent-clarify-count">
            {answeredCount} of {requiredNeeds.length} chosen
          </span>
          <button
            type="button"
            className="ent-primary-btn"
            disabled={!allAnswered || loading}
            onClick={() => submitClarify(message)}
          >
            Continue with these choices
          </button>
        </div>
      </div>
    );
  };

  return (
    <div className="enterprise-thread ent-ask-thread">
      {messages.map((message) =>
        message.role === "user" ? (
          <article key={message.id} data-role="user">
            <p>{message.content}</p>
          </article>
        ) : (
          <article key={message.id} data-role="assistant" className="ent-ask-answer">
            <div className="ent-answer-head">
              <span className="ent-msg-label">Alan</span>
              {message.plannerMeta?.used_model || message.plannerMeta?.model ? (
                <span
                  className="ent-ai-chip"
                  data-planner-model={
                    message.plannerMeta.used_model ?? message.plannerMeta.model ?? ""
                  }
                >
                  Planned with AI ·{" "}
                  {plainModelName(message.plannerMeta.used_model ?? message.plannerMeta.model)}
                </span>
              ) : null}
              {message.createdAt ? (
                <span className="ent-answer-when">{formatDateTime(message.createdAt)}</span>
              ) : null}
            </div>

            {message.content ? (
              <p className="ent-answer-prose">{message.content}</p>
            ) : null}

            {message.skillCommand ? (
              message.skillCommand.invoked ||
              message.skillCommand.kind === "skill_invoked" ? (
                <SkillUsedBadge
                  name={message.skillCommand.skill?.name ?? "Approved skill"}
                />
              ) : (
                <SkillCommandPanel
                  payload={message.skillCommand}
                  mode="ask"
                  onRunCommand={(command) => submitNew(command)}
                  disabled={loading}
                />
              )
            ) : null}

            {message.clarify ? renderClarify(message) : null}

            {message.artifacts?.map((entry, index) => (
              <div className="ent-ask-artifact" key={`${message.id}-artifact-${index}`}>
                <div className="ent-result-scope">
                  <span className="ent-result-scope-label">Scope</span>
                  <span>{entry.scopeSummary}</span>
                </div>
                <AnswerView
                  artifact={entry.artifact}
                  createdAt={entry.createdAt ?? entry.artifact.as_of}
                  citations={message.citations}
                  approvalIds={message.approvalIds}
                  toolTrace={message.fixtureTrace}
                  plannerMeta={message.plannerMeta}
                  showAlanLabel={false}
                />
              </div>
            ))}

            {message.refusals?.map((refusal, index) => (
              <RefusalNotice key={`${message.id}-refusal-${index}`} refusal={refusal} />
            ))}

            {message.followUps && message.followUps.length > 0 ? (
              <div className="ent-followups">
                <span className="ent-followups-label">Ask next</span>
                {message.followUps.map((followUp) => (
                  <button
                    type="button"
                    className="ent-followup"
                    key={followUp}
                    disabled={loading}
                    onClick={() => submitNew(followUp)}
                  >
                    {followUp}
                  </button>
                ))}
              </div>
            ) : null}
          </article>
        ),
      )}

      {loading ? (
        <article className="ent-ask-loading" data-role="assistant" aria-live="polite">
          <span className="ent-thinking-dots" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <div>
            <strong>Alan is researching</strong>
            <p>Reading the question, checking connected school records and shaping the answer.</p>
          </div>
        </article>
      ) : null}

      {error ? (
        <div className="ent-error-card ent-inline-error" role="alert">
          <h3>Alan couldn't finish that answer</h3>
          <p>{error}</p>
          {failedQuestion ? (
            <button
              type="button"
              className="ent-secondary-btn"
              onClick={() => submitNew(failedQuestion)}
            >
              Try again
            </button>
          ) : null}
        </div>
      ) : null}

      <form className="ent-composer-form" onSubmit={skillPalette.handleSubmit}>
        <span className="ent-composer-plus" aria-hidden="true">
          +
        </span>
        <input
          ref={inputRef}
          className="ent-composer-input"
          value={question}
          onChange={(event) => skillPalette.handleChange(event.target.value)}
          onKeyDown={skillPalette.handleKeyDown}
          placeholder="Ask about attendance or scores… or type /skills"
          aria-label="Ask Alan a question or a slash command"
          role="combobox"
          aria-expanded={skillPalette.open}
          aria-controls="ent-ask-skill-palette"
          aria-autocomplete="list"
          aria-activedescendant={
            skillPalette.open && skillPalette.skills[skillPalette.highlight]
              ? `ent-ask-skill-palette-${skillPalette.skills[skillPalette.highlight].skill_id}`
              : undefined
          }
          disabled={loading}
          autoComplete="off"
        />
        <button
          type="submit"
          className="ent-composer-send"
          aria-label="Ask Alan"
          disabled={!question.trim() || loading}
        >
          ↑
        </button>
      </form>
      <SkillPalette
        id="ent-ask-skill-palette"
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
      <div className="ent-composer-tools">
        <button
          type="button"
          className="ent-skill-quick-btn"
          disabled={loading || skillPalette.busy}
          onClick={skillPalette.openPalette}
        >
          /skills
        </button>
        <span className="ent-composer-note">
          Type <code>/skills</code> to pick a skill from the list. Choose with the
          arrow keys or your mouse, then type what you want and press Enter. Ask
          only reads records and explains what it finds.
        </span>
      </div>
    </div>
  );
}
