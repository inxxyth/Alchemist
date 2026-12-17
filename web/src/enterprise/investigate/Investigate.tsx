import { useEffect, useRef, useState } from "react";

import { AnswerView } from "../answer/AnswerView";
import { fetchPlannerCatalog, runUniversalInvestigation } from "../api/investigate";
import { InvestigationCanvas, RefusalNotice } from "../canvas/InvestigationCanvas";
import { plainModelName } from "../plain";
import { SkillCommandPanel } from "../skills/SkillCommandPanel";
import { SkillPalette, SkillUsedBadge, useSkillPalette } from "../skills/SkillPalette";
import type {
  ClarifyOptions,
  InvestigationOverride,
  PlannerCatalog,
  UniversalAnswer,
} from "../types";

export interface InvestigatePreset {
  question: string;
  nonce: number;
}

function unique(values: string[]): string[] {
  return [...new Set(values)];
}

function sectionsAvailable(
  catalog: PlannerCatalog | null,
  grade?: string,
): string[] {
  if (!catalog) return [];
  if (grade && catalog.sections_by_grade[grade]) {
    return [...catalog.sections_by_grade[grade]];
  }
  return unique(Object.values(catalog.sections_by_grade).flat());
}

function subjectsAvailable(
  catalog: PlannerCatalog | null,
  grade?: string,
): string[] {
  if (!catalog) return [];
  if (grade && catalog.subjects_by_grade[grade]) {
    return [...catalog.subjects_by_grade[grade]];
  }
  return unique(Object.values(catalog.subjects_by_grade).flat()).sort();
}

function withOverride(
  catalog: PlannerCatalog | null,
  current: InvestigationOverride,
  key: keyof InvestigationOverride,
  value: string | undefined,
): InvestigationOverride {
  const next: InvestigationOverride = { ...current };
  const mutable = next as unknown as Record<string, unknown>;
  if (!value || value === "all") {
    delete mutable[key];
  } else {
    mutable[key] = value;
  }
  if (key === "topic" && next.topic === "attendance") {
    delete next.subject;
    delete next.assessment_unit;
  }
  if (key === "subject" && next.subject && !next.topic) {
    next.topic = "assessment";
  }
  if (key === "grade") {
    if (next.section_label) {
      const allowed = sectionsAvailable(catalog, next.grade);
      if (!allowed.includes(next.section_label)) delete next.section_label;
    }
    if (next.subject) {
      const allowed = subjectsAvailable(catalog, next.grade);
      if (!allowed.includes(next.subject)) delete next.subject;
    }
  }
  if (key === "section_label" && next.section_label && catalog) {
    delete next.grade;
    for (const [grade, labels] of Object.entries(catalog.sections_by_grade)) {
      if (labels.includes(next.section_label)) {
        next.grade = grade;
        break;
      }
    }
  }
  return next;
}

function ClarifyChips({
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

export function Investigate({ preset }: { preset?: InvestigatePreset | null }) {
  const [catalog, setCatalog] = useState<PlannerCatalog | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [overrides, setOverrides] = useState<InvestigationOverride>({});
  const [answer, setAnswer] = useState<UniversalAnswer | null>(null);
  const [clarifyChoices, setClarifyChoices] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openCanvases, setOpenCanvases] = useState<Record<number, boolean>>({});
  const requestSeq = useRef(0);
  const lastPreset = useRef<number>(-1);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let alive = true;
    fetchPlannerCatalog()
      .then((data) => {
        if (alive) setCatalog(data);
      })
      .catch(() => {
        if (alive) {
          setCatalogError(
            "The investigation service isn't connected right now. Make sure the preview service is running, then refresh.",
          );
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  const run = (
    questionText: string,
    nextOverrides: InvestigationOverride,
    displayText?: string,
  ) => {
    const trimmed = questionText.trim();
    if (!trimmed) return;
    setQuestion(displayText ?? trimmed);
    setOverrides(nextOverrides);
    setLoading(true);
    setError(null);
    setAnswer(null);
    setClarifyChoices({});
    setOpenCanvases({});
    const seq = ++requestSeq.current;
    runUniversalInvestigation(trimmed, nextOverrides)
      .then((result) => {
        if (seq !== requestSeq.current) return;
        setAnswer(result);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (seq !== requestSeq.current) return;
        setLoading(false);
        setError(
          err instanceof Error && err.message
            ? err.message
            : "Alan couldn't start that investigation just now. Please try again.",
        );
      });
  };

  const skillPalette = useSkillPalette({
    value: question,
    setValue: setQuestion,
    inputRef,
    disabled: loading,
    onSubmit: (text) => run(text, overrides),
  });

  useEffect(() => {
    if (!preset || !preset.question || preset.nonce === lastPreset.current) return;
    lastPreset.current = preset.nonce;
    run(preset.question, {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset?.nonce]);

  const pickOverride = (
    key: keyof InvestigationOverride,
    value: string | undefined,
  ) => {
    setOverrides((current) => withOverride(catalog, current, key, value));
  };

  const toggleClarifyChoice = (key: string, value: string) => {
    setClarifyChoices((current) => {
      if (current[key] === value) {
        const next = { ...current };
        delete next[key];
        return next;
      }
      return { ...current, [key]: value };
    });
  };

  const applyClarifyChoices = () => {
    let next: InvestigationOverride = { ...overrides };
    for (const key of ["topic", "grade", "subject", "section_label"] as const) {
      const choice = clarifyChoices[key];
      if (choice) next = withOverride(catalog, next, key, choice);
    }
    const periodChoice = clarifyChoices.period;
    if (periodChoice === "full term") {
      delete next.baseline_weeks;
      delete next.current_weeks;
    } else if (periodChoice === "compare first weeks with latest weeks") {
      const maxWeek =
        catalog?.max_week ??
        Math.max(...(answer?.options?.weeks ?? []), 4);
      if (maxWeek >= 4) {
        const half = Math.max(1, Math.floor(maxWeek / 2));
        const start = Math.max(1, maxWeek - 2);
        next = {
          ...next,
          baseline_weeks: [1, half],
          current_weeks: [start, maxWeek],
        };
      }
    }
    run(question, next);
  };

  const clearScope = () => setOverrides({});

  const gradeOptions = catalog?.grades ?? [];
  const sections = sectionsAvailable(catalog, overrides.grade);
  const subjects = subjectsAvailable(catalog, overrides.grade);
  const hasOverrides = Object.keys(overrides).length > 0;

  const renderClarify = (data: UniversalAnswer) => {
    const options: ClarifyOptions = data.options ?? {};
    const needs = data.needs ?? [];
    const chosenGrade = clarifyChoices.grade ?? overrides.grade;
    const clarifySections: string[] =
      chosenGrade && options.sections_by_grade?.[chosenGrade]
        ? options.sections_by_grade[chosenGrade]
        : unique(Object.values(options.sections_by_grade ?? {}).flat());
    const clarifySubjects: string[] =
      chosenGrade && options.subjects_by_grade?.[chosenGrade]
        ? options.subjects_by_grade[chosenGrade]
        : unique(Object.values(options.subjects_by_grade ?? {}).flat()).sort();
    const topicChoices = (options.topics ?? catalog?.topics ?? []).map((topic) => ({
      value: topic.id,
      label: topic.label,
    }));
    const weeks = options.weeks ?? [];
    const maxWeek = weeks.length > 0 ? Math.max(...weeks) : 0;
    const requiredNeeds = needs.length > 0 ? needs : ["topic"];
    const answeredCount = requiredNeeds.filter((need) =>
      Boolean(clarifyChoices[need]),
    ).length;
    const allAnswered = requiredNeeds.every((need) =>
      Boolean(clarifyChoices[need]),
    );

    return (
      <section className="ent-clarify-card" aria-live="polite">
        <div className="ent-clarify-head">
          <span className="ent-msg-label">Alan</span>
          <span className="ent-ai-chip">
            {requiredNeeds.length} {requiredNeeds.length === 1 ? "choice" : "choices"} needed
          </span>
        </div>
        <h3>{data.message}</h3>
        <p className="ent-clarify-hint">
          Choose every answer below, then continue once. Alan will continue the investigation
          with all your choices together.
        </p>
        <div className="ent-clarify-groups">
          {requiredNeeds.includes("topic") ? (
            <ClarifyChips
              label="Topic"
              choices={topicChoices}
              selected={clarifyChoices.topic}
              onPick={(value) => toggleClarifyChoice("topic", value)}
            />
          ) : null}
          {requiredNeeds.includes("grade") ? (
            <ClarifyChips
              label="Grade"
              choices={(options.grades ?? gradeOptions).map((item) => ({
                value: item,
                label: `Grade ${item}`,
              }))}
              selected={clarifyChoices.grade}
              onPick={(value) => toggleClarifyChoice("grade", value)}
            />
          ) : null}
          {requiredNeeds.includes("subject") ? (
            <ClarifyChips
              label="Subject"
              choices={clarifySubjects.map((item) => ({ value: item, label: item }))}
              selected={clarifyChoices.subject}
              onPick={(value) => toggleClarifyChoice("subject", value)}
            />
          ) : null}
          {requiredNeeds.includes("section") ? (
            <ClarifyChips
              label="Section"
              choices={clarifySections.map((item) => ({
                value: item,
                label: `Section ${item}`,
              }))}
              selected={clarifyChoices.section_label}
              onPick={(value) => toggleClarifyChoice("section_label", value)}
            />
          ) : null}
          {requiredNeeds.includes("period") ? (
            <ClarifyChips
              label="Time period"
              choices={[
                { value: "full term", label: "Use the full term" },
                ...(maxWeek >= 4
                  ? [
                      {
                        value: "compare first weeks with latest weeks",
                        label: "First weeks compared with the latest weeks",
                      },
                    ]
                  : []),
              ]}
              selected={clarifyChoices.period}
              onPick={(value) => toggleClarifyChoice("period", value)}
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
            onClick={applyClarifyChoices}
          >
            Continue with these choices
          </button>
        </div>
      </section>
    );
  };

  const renderFollowUps = (followUps: string[]) => {
    if (followUps.length === 0) return null;
    return (
      <div className="ent-followups ent-followups-lg">
        <span className="ent-followups-label">Ask next</span>
        {followUps.map((followUp) => (
          <button
            type="button"
            className="ent-followup"
            key={followUp}
            onClick={() => run(followUp, overrides)}
          >
            {followUp}
          </button>
        ))}
      </div>
    );
  };

  const renderResults = (data: UniversalAnswer) => {
    const results = data.results ?? [];
    const artifactResults = results.filter(
      (result) => result.kind === "artifact" && result.artifact,
    );
    const firstArtifactIndex = results.findIndex(
      (result) => result.kind === "artifact" && Boolean(result.artifact),
    );
    const model = data.planner?.used_model ?? data.planner?.model;
    return (
      <>
        <section className="ent-plan-card">
          <div className="ent-plan-head">
            <span className="ent-msg-label">Alan</span>
            {model ? (
              <span className="ent-ai-chip" data-planner-model={model}>
                Planned with AI · {plainModelName(model)}
              </span>
            ) : null}
            <span className="ent-plan-scope">
              {artifactResults.length > 1
                ? `${artifactResults.length} connected investigations`
                : "Grounded in school records"}
            </span>
          </div>
          {data.interpretation ? (
            <p className="ent-plan-interpretation">{data.interpretation}</p>
          ) : null}
          {(data.steps ?? []).length > 0 ? (
            <ol className="ent-plan-steps">
              {(data.steps ?? []).map((step, idx) => (
                <li key={`${step}-${idx}`}>{step}</li>
              ))}
            </ol>
          ) : null}
        </section>

        <div className="ent-result-list" aria-live="polite">
          {results.map((result, index) => {
            if (result.kind === "artifact" && result.artifact) {
              const isFirstArtifact = index === firstArtifactIndex;
              const canvasOpen = Boolean(openCanvases[index]);
              return (
                <article className="ent-result-card" key={`artifact-${index}`}>
                  <div className="ent-result-scope">
                    <span className="ent-result-scope-label">
                      {results.length > 1 ? `Investigation ${index + 1}` : "Scope"}
                    </span>
                    <span>{result.scope_summary}</span>
                  </div>
                  <AnswerView
                    artifact={result.artifact}
                    createdAt={result.artifact.as_of}
                    steps={data.steps ?? []}
                    plannerMeta={data.planner}
                    followUps={isFirstArtifact ? data.follow_ups ?? [] : []}
                    onFollowUp={(followUp) => run(followUp, overrides)}
                    onOpenCanvas={() =>
                      setOpenCanvases((current) => ({
                        ...current,
                        [index]: !current[index],
                      }))
                    }
                    canvasOpen={canvasOpen}
                  />
                  {canvasOpen ? (
                    <div className="ent-result-canvas">
                      <InvestigationCanvas artifact={result.artifact} />
                    </div>
                  ) : null}
                </article>
              );
            }
            if (result.kind === "refusal" && result.refusal) {
              return (
                <article className="ent-result-card is-refusal" key={`refusal-${index}`}>
                  <div className="ent-result-scope">
                    <span className="ent-result-scope-label">Could not answer</span>
                    <span>{result.scope_summary}</span>
                  </div>
                  <RefusalNotice refusal={result.refusal} />
                </article>
              );
            }
            return null;
          })}
        </div>
        {firstArtifactIndex === -1 ? renderFollowUps(data.follow_ups ?? []) : null}
      </>
    );
  };

  return (
    <section className="enterprise-investigate">
      <header className="ent-view-head ent-investigate-head">
        <div className="ent-view-head-main">
          <div className="ent-eyebrow">Investigate</div>
          <h2>Investigate anything in your school</h2>
          <p>
            Ask a question in plain English. Alan works out the right scope, checks the school
            records and opens the full answer with evidence, likely explanations and next steps.
          </p>
        </div>
        <div className="ent-ai-badge">
          <span className="ent-ai-dot" aria-hidden="true" />
          AI-planned · grounded in records
        </div>
      </header>

      <section className="ent-investigate-panel">
        <form className="ent-investigate-form" onSubmit={skillPalette.handleSubmit}>
          <label className="ent-sr-only" htmlFor="ent-investigate-question">
            What do you want to investigate?
          </label>
          <div className="ent-investigate-input-wrap">
            <span className="ent-investigate-spark" aria-hidden="true">
              ✦
            </span>
            <input
              ref={inputRef}
              id="ent-investigate-question"
              className="ent-investigate-input"
              value={question}
              onChange={(event) => skillPalette.handleChange(event.target.value)}
              onKeyDown={skillPalette.handleKeyDown}
              placeholder={
                catalog?.examples?.[0]
                  ? `Try: ${catalog.examples[0]}`
                  : "Ask about attendance or assessment in any grade or section… or type /skills"
              }
              role="combobox"
              aria-expanded={skillPalette.open}
              aria-controls="ent-investigate-skill-palette"
              aria-autocomplete="list"
              aria-activedescendant={
                skillPalette.open && skillPalette.skills[skillPalette.highlight]
                  ? `ent-investigate-skill-palette-${skillPalette.skills[skillPalette.highlight].skill_id}`
                  : undefined
              }
              disabled={loading}
              autoComplete="off"
            />
            <button
              type="submit"
              className="ent-investigate-submit"
              disabled={!question.trim() || loading}
            >
              {loading ? "Investigating…" : "Investigate"}
            </button>
          </div>
        </form>
        <SkillPalette
          id="ent-investigate-skill-palette"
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

        {catalog && catalog.examples.length > 0 ? (
          <div className="ent-example-row">
            <span className="ent-example-label">Try one</span>
            <div className="ent-chip-row">
              {catalog.examples.map((example) => (
                <button
                  type="button"
                  className="ent-example-chip"
                  key={example}
                  disabled={loading}
                  onClick={() => run(example, overrides)}
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        ) : null}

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
            arrow keys or your mouse, then say what you want it to do and press Enter.
            Investigation only reads school records.
          </span>
        </div>

        {catalogError ? (
          <div className="ent-inline-warning" role="status">
            {catalogError}
          </div>
        ) : null}

        <details className="ent-scope-panel">
          <summary>
            Refine the scope
            {hasOverrides ? (
              <span className="ent-scope-active">Choices applied</span>
            ) : (
              <span className="ent-scope-hint">Optional — Alan detects the scope from your question</span>
            )}
          </summary>
          <div className="ent-scope-body">
            <div className="ent-scope-row">
              <span className="ent-scope-label">Topic</span>
              <div className="ent-chip-row">
                <button
                  type="button"
                  className={
                    !overrides.topic ? "ent-choice-chip is-selected" : "ent-choice-chip"
                  }
                  onClick={() => pickOverride("topic", undefined)}
                >
                  Any topic
                </button>
                <button
                  type="button"
                  className={
                    overrides.topic === "attendance"
                      ? "ent-choice-chip is-selected"
                      : "ent-choice-chip"
                  }
                  onClick={() => pickOverride("topic", "attendance")}
                >
                  Attendance
                </button>
                <button
                  type="button"
                  className={
                    overrides.topic === "assessment"
                      ? "ent-choice-chip is-selected"
                      : "ent-choice-chip"
                  }
                  onClick={() => pickOverride("topic", "assessment")}
                >
                  Assessment
                </button>
              </div>
            </div>

            {gradeOptions.length > 0 ? (
              <div className="ent-scope-row">
                <span className="ent-scope-label">Grade</span>
                <div className="ent-chip-row">
                  <button
                    type="button"
                    className={
                      !overrides.grade ? "ent-choice-chip is-selected" : "ent-choice-chip"
                    }
                    onClick={() => pickOverride("grade", undefined)}
                  >
                    Any grade
                  </button>
                  {gradeOptions.map((grade) => (
                    <button
                      type="button"
                      className={
                        overrides.grade === grade
                          ? "ent-choice-chip is-selected"
                          : "ent-choice-chip"
                      }
                      key={grade}
                      onClick={() => pickOverride("grade", grade)}
                    >
                      Grade {grade}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}

            {overrides.topic !== "attendance" && subjects.length > 0 ? (
              <div className="ent-scope-row">
                <span className="ent-scope-label">Subject</span>
                <div className="ent-chip-row">
                  <button
                    type="button"
                    className={
                      !overrides.subject ? "ent-choice-chip is-selected" : "ent-choice-chip"
                    }
                    onClick={() => pickOverride("subject", undefined)}
                  >
                    Any subject
                  </button>
                  {subjects.map((subject) => (
                    <button
                      type="button"
                      className={
                        overrides.subject === subject
                          ? "ent-choice-chip is-selected"
                          : "ent-choice-chip"
                      }
                      key={subject}
                      onClick={() => pickOverride("subject", subject)}
                    >
                      {subject}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}

            {sections.length > 0 ? (
              <div className="ent-scope-row">
                <span className="ent-scope-label">Section</span>
                <div className="ent-chip-row">
                  <button
                    type="button"
                    className={
                      !overrides.section_label ? "ent-choice-chip is-selected" : "ent-choice-chip"
                    }
                    onClick={() => pickOverride("section_label", undefined)}
                  >
                    All sections
                  </button>
                  {sections.map((section) => (
                    <button
                      type="button"
                      className={
                        overrides.section_label === section
                          ? "ent-choice-chip is-selected"
                          : "ent-choice-chip"
                      }
                      key={section}
                      onClick={() => pickOverride("section_label", section)}
                    >
                      Section {section}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}

            {hasOverrides ? (
              <button type="button" className="ent-clear-scope" onClick={clearScope}>
                Clear scope choices
              </button>
            ) : null}
          </div>
        </details>
      </section>

      {loading ? (
        <section className="ent-investigate-loading" aria-live="polite" aria-busy="true">
          <span className="ent-thinking-dots" aria-hidden="true">
            <span />
            <span />
            <span />
          </span>
          <div>
            <strong>Alan is planning the investigation</strong>
            <p>
              Reading your question, choosing the scope and checking the connected school records.
            </p>
          </div>
        </section>
      ) : null}

      {error ? (
        <section className="ent-error-card" role="alert">
          <h3>That investigation couldn't start</h3>
          <p>{error}</p>
          <button
            type="button"
            className="ent-secondary-btn"
            onClick={() => run(question, overrides)}
          >
            Try again
          </button>
        </section>
      ) : null}

      {answer && !loading ? (
        <div className="ent-investigate-result">
          {answer.skill_command ? (
            answer.skill_command.invoked ||
            answer.skill_command.kind === "skill_invoked" ? (
              <SkillUsedBadge
                name={answer.skill_command.skill?.name ?? "Approved skill"}
              />
            ) : (
              <SkillCommandPanel
                payload={answer.skill_command}
                mode="ask"
                onRunCommand={(command) => run(command, overrides)}
                disabled={loading}
              />
            )
          ) : null}
          {answer.status === "clarify" ? renderClarify(answer) : null}
          {answer.status === "refusal" ? (
            <>
              {answer.skill_command ? (
                answer.refusal ? (
                  <RefusalNotice refusal={answer.refusal} />
                ) : null
              ) : (
                <div className="ent-result-card is-refusal">
                  {answer.planner?.used_model || answer.planner?.model ? (
                    <div className="ent-plan-head">
                      <span className="ent-msg-label">Alan</span>
                      <span
                        className="ent-ai-chip"
                        data-planner-model={
                          answer.planner?.used_model ?? answer.planner?.model ?? ""
                        }
                      >
                        Planned with AI ·{" "}
                        {plainModelName(answer.planner?.used_model ?? answer.planner?.model)}
                      </span>
                    </div>
                  ) : null}
                  <RefusalNotice
                    refusal={
                      answer.refusal ?? {
                        code: "NO_EVIDENCE",
                        message: answer.message,
                      }
                    }
                  />
                </div>
              )}
              {renderFollowUps(answer.follow_ups ?? [])}
            </>
          ) : null}
          {answer.status === "artifact" || answer.status === "mixed"
            ? answer.skill_command && !answer.skill_command.invoked
              ? null
              : renderResults(answer)
            : null}
        </div>
      ) : null}

      {!answer && !loading && !error ? (
        <section className="ent-topic-grid" aria-label="What Alan can investigate">
          {(catalog?.topics ?? []).map((topic) => (
            <article className="ent-topic-card" key={topic.id}>
              <div className="ent-topic-top">
                <span className="ent-topic-mark" aria-hidden="true">
                  {topic.label.charAt(0)}
                </span>
                <h3>{topic.label}</h3>
              </div>
              <p>{topic.description}</p>
              <span className="ent-topic-needs">
                Ask about any connected grade
                {(topic.optional ?? []).length > 0 ? " — you can narrow by section, subject or weeks" : ""}
              </span>
            </article>
          ))}
          {!catalog && !catalogError ? (
            <p className="ent-topic-loading">Loading the connected school records…</p>
          ) : null}
        </section>
      ) : null}
    </section>
  );
}
