import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type {
  GradingAnalytics,
  GradingAnswer,
  GradingAssessment,
  GradingQueueItem,
  GradingSubmission,
} from "../api/types";
import {
  DataTable,
  EmptyState,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatTile,
  StatusBadge,
} from "../components/Ui";
import {
  boundaryLabel,
  confidenceTone,
  evidenceSummary,
  gradingApprovalHref,
  reviewReasonLabel,
  submissionStatusTone,
  unresolvedAnswers,
} from "../lib/grading";
import { truncate } from "../lib/format";

const GRADE_BOUNDARIES = "A*:90,A:80,B:70,C:60,D:50,E:40";

const DEMO_QUESTIONS = JSON.stringify(
  [
    {
      question_no: 1,
      question_type: "mcq",
      prompt: "Which quantity is measured in newtons?",
      max_marks: 1,
      answer_key: { options: ["Force", "Energy", "Power"], correct: "A" },
    },
    {
      question_no: 2,
      question_type: "numeric",
      prompt: "A 2 kg mass accelerates at 3 m/s². Calculate the force in N.",
      max_marks: 2,
      answer_key: { value: 6, tolerance: 0.1, units: "N" },
    },
    {
      question_no: 3,
      question_type: "short_answer",
      prompt: "Name the force opposing motion between two surfaces.",
      max_marks: 1,
      answer_key: { accepted: ["friction", "frictional force"] },
    },
    {
      question_no: 4,
      question_type: "structured",
      prompt: "Explain how temperature affects the rate of a reaction.",
      max_marks: 3,
      rubric: {
        criteria: [
          {
            name: "Particles collide more frequently",
            max_marks: 1.5,
            keywords: ["collide", "frequently", "particles"],
          },
          {
            name: "Activation energy link",
            max_marks: 1.5,
            keywords: ["activation energy", "rate"],
          },
        ],
      },
    },
    {
      question_no: 5,
      question_type: "essay",
      prompt: "Evaluate the forces acting on a falling object.",
      max_marks: 4,
      rubric: {
        criteria: [
          { name: "Weight", max_marks: 2, keywords: ["weight", "gravity"] },
          {
            name: "Air resistance",
            max_marks: 2,
            keywords: ["air resistance", "drag"],
          },
        ],
      },
    },
  ],
  null,
  2,
);

function parseBoundaries(text: string): Record<string, number> {
  const boundaries: Record<string, number> = {};
  for (const part of text.split(",")) {
    const [label, value] = part.split(":");
    if (!label?.trim() || value === undefined) continue;
    const numeric = Number(value.trim());
    if (Number.isFinite(numeric)) boundaries[label.trim()] = numeric;
  }
  return boundaries;
}

function ReviewForm({
  answer,
  busy,
  onSubmit,
}: {
  answer: GradingAnswer;
  busy: boolean;
  onSubmit: (body: {
    answer_id: number;
    decision: string;
    new_score?: number;
    reason: string;
  }) => void;
}) {
  const initialDecision = answer.requires_human_review ? "OVERRIDE" : "ACCEPT";
  const [decision, setDecision] = useState(initialDecision);
  const [score, setScore] = useState(String(answer.score ?? ""));
  const [reason, setReason] = useState("");

  return (
    <form
      className="form-row grading-review"
      data-testid="grading-review"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit({
          answer_id: answer.answer_id,
          decision,
          new_score: decision === "OVERRIDE" ? Number(score) : undefined,
          reason,
        });
      }}
    >
      <label>
        Decision
        <select
          name="decision"
          value={decision}
          onChange={(event) => setDecision(event.target.value)}
        >
          <option value="ACCEPT">Accept machine mark</option>
          <option value="OVERRIDE">Override mark</option>
          <option value="REJECT">Reject / re-mark</option>
        </select>
      </label>
      <label>
        New score (0–{answer.max_score})
        <input
          name="new_score"
          value={score}
          inputMode="decimal"
          disabled={decision !== "OVERRIDE"}
          onChange={(event) => setScore(event.target.value)}
        />
      </label>
      <label>
        Reason
        <input
          name="reason"
          value={reason}
          placeholder="Why is this mark changing?"
          onChange={(event) => setReason(event.target.value)}
        />
      </label>
      <button type="submit" className="btn" disabled={busy}>
        Record review
      </button>
    </form>
  );
}

function AnswerCard({
  answer,
  busy,
  onReview,
}: {
  answer: GradingAnswer;
  busy: boolean;
  onReview: (body: {
    answer_id: number;
    decision: string;
    new_score?: number;
    reason: string;
  }) => void;
}) {
  return (
    <article className="card grading-answer" data-testid="grading-answer">
      <header className="grading-answer-head">
        <div>
          <h3>
            Q{answer.question_no} · {answer.question_type.replaceAll("_", " ")}
          </h3>
          <p className="muted">{truncate(answer.prompt ?? "", 140)}</p>
        </div>
        <div className="grading-answer-score">
          <strong>
            {answer.score === null ? "—" : answer.score} / {answer.max_score}
          </strong>
          <span className={`badge badge-${confidenceTone(answer.confidence)}`} data-testid="grading-confidence">
            {answer.confidence === null
              ? "no confidence"
              : `${Math.round(answer.confidence * 100)}% confidence`}
          </span>
        </div>
      </header>
      <p className="muted">{evidenceSummary(answer)}</p>
      {answer.review_reasons.length ? (
        <p>
          {answer.review_reasons.map((reason) => (
            <span key={reason} className="badge badge-warning">
              {reviewReasonLabel(reason)}
            </span>
          ))}
        </p>
      ) : null}
      {answer.evidence.length ? (
        <details>
          <summary>Evidence ({answer.evidence.length})</summary>
          <ul className="grading-evidence">
            {answer.evidence.map((item, index) => (
              <li key={`${item.criterion_id ?? "criterion"}-${index}`}>
                <strong>{item.criterion ?? item.criterion_id ?? "Criterion"}</strong>
                {item.awarded !== null && item.awarded !== undefined ? (
                  <span>
                    {" "}
                    · awarded {item.awarded}
                    {item.max_marks ? ` / ${item.max_marks}` : ""}
                  </span>
                ) : null}
                {item.matched_evidence?.length ? (
                  <div className="muted">
                    Matched: {item.matched_evidence.join(", ")}
                  </div>
                ) : null}
                {item.rationale ? <div className="muted">{item.rationale}</div> : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {answer.response_text || answer.ocr_text ? (
        <details>
          <summary>Response</summary>
          <pre>{answer.ocr_text ?? answer.response_text}</pre>
        </details>
      ) : null}
      {answer.response_media_ref ? (
        <p className="muted">Scan: {answer.response_media_ref}</p>
      ) : null}
      <ReviewForm answer={answer} busy={busy} onSubmit={onReview} />
    </article>
  );
}

export function Grading() {
  const [assessments, setAssessments] = useState<GradingAssessment[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [assessment, setAssessment] = useState<GradingAssessment | null>(null);
  const [submissions, setSubmissions] = useState<GradingSubmission[]>([]);
  const [submission, setSubmission] = useState<GradingSubmission | null>(null);
  const [queue, setQueue] = useState<GradingQueueItem[]>([]);
  const [analytics, setAnalytics] = useState<GradingAnalytics | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("IGCSE Physics — Forces");
  const [subject, setSubject] = useState("Physics");
  const [gradeLevel, setGradeLevel] = useState("9");
  const [track, setTrack] = useState("IGCSE");
  const [boundaries, setBoundaries] = useState(GRADE_BOUNDARIES);
  const [questionsText, setQuestionsText] = useState(DEMO_QUESTIONS);
  const [csvText, setCsvText] = useState("");
  const [ingestStudent, setIngestStudent] = useState("");
  const [ingestAnswers, setIngestAnswers] = useState("[]");
  const [notice, setNotice] = useState<string | null>(null);
  const [approvalId, setApprovalId] = useState<string | null>(null);
  const assessmentSeq = useRef(0);
  const submissionSeq = useRef(0);

  async function refreshAssessments() {
    try {
      const response = await api.gradingAssessments({ limit: 100 });
      setAssessments(response.assessments);
      if (selectedId === null && response.assessments.length) {
        await selectAssessment(response.assessments[0].assessment_id);
      }
    } catch (err) {
      setError(err);
    }
  }

  async function refreshQueue() {
    try {
      const response = await api.gradingQueue({ limit: 100 });
      setQueue(response.queue);
    } catch (err) {
      setError(err);
    }
  }

  async function selectAssessment(assessmentId: number) {
    const seq = ++assessmentSeq.current;
    submissionSeq.current += 1;
    setSelectedId(assessmentId);
    setSubmission(null);
    try {
      const [detail, report] = await Promise.all([
        api.gradingAssessment(assessmentId),
        api.gradingAnalytics({ assessment_id: assessmentId }),
      ]);
      if (seq !== assessmentSeq.current) return;
      setAssessment(detail.assessment);
      setSubmissions(detail.submissions);
      setAnalytics(report);
    } catch (err) {
      if (seq === assessmentSeq.current) setError(err);
    }
  }

  async function selectSubmission(submissionId: number) {
    const seq = ++submissionSeq.current;
    try {
      const response = await api.gradingSubmission(submissionId);
      if (seq !== submissionSeq.current) return;
      setApprovalId(null);
      if (response.submission.assessment_id !== selectedId) {
        await selectAssessment(response.submission.assessment_id);
        if (seq !== submissionSeq.current) return;
      }
      setSubmission(response.submission);
    } catch (err) {
      if (seq === submissionSeq.current) setError(err);
    }
  }

  useEffect(() => {
    void refreshAssessments();
    void refreshQueue();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function createAssessment() {
    await run(async () => {
      let questions: unknown;
      try {
        questions = JSON.parse(questionsText);
      } catch {
        throw new Error("Questions must be valid JSON.");
      }
      const created = await api.gradingAssessmentCreate({
        title,
        subject,
        grade_level: Number(gradeLevel),
        curriculum_track: track,
        grade_boundaries: parseBoundaries(boundaries),
        questions,
        status: "ACTIVE",
      });
      setShowCreate(false);
      setNotice(`Assessment ${created.assessment.assessment_id} created.`);
      await refreshAssessments();
      await selectAssessment(created.assessment.assessment_id);
      await refreshQueue();
    });
  }

  async function importCsv() {
    if (!selectedId) return;
    await run(async () => {
      const result = await api.gradingCsvImport(selectedId, csvText);
      setNotice(`CSV import: ${result.imported} submission(s), ${result.rejected.length} rejected.`);
      await selectAssessment(selectedId);
      await refreshQueue();
    });
  }

  async function ingestTyped() {
    if (!selectedId) return;
    await run(async () => {
      let answers: unknown;
      try {
        answers = JSON.parse(ingestAnswers);
      } catch {
        throw new Error("Answers must be valid JSON.");
      }
      const result = await api.gradingSubmissionIngest(selectedId, {
        student_id: Number(ingestStudent),
        answers,
      });
      setNotice(`Submission ${result.submission.submission_id} received.`);
      await selectAssessment(selectedId);
      await refreshQueue();
    });
  }

  async function grade(force = false) {
    if (!submission) return;
    await run(async () => {
      const result = await api.gradingGrade(submission.submission_id, force);
      setNotice(
        result.status === "IDEMPOTENT"
          ? "Already graded; pass force to regrade."
          : `Graded: ${result.submission.percentage ?? 0}% · ${result.submission.status}.`,
      );
      await refreshQueue();
      if (selectedId) await selectAssessment(selectedId);
      setSubmission(result.submission);
    });
  }

  async function review(body: {
    answer_id: number;
    decision: string;
    new_score?: number;
    reason: string;
  }) {
    if (!submission) return;
    await run(async () => {
      const result = await api.gradingReview(submission.submission_id, body);
      setNotice(`Review recorded for answer ${body.answer_id}.`);
      await refreshQueue();
      if (selectedId) await selectAssessment(selectedId);
      setSubmission(result.submission);
    });
  }

  async function publish() {
    if (!submission) return;
    await run(async () => {
      const result = await api.gradingPublish(submission.submission_id);
      setApprovalId(result.approval_id ?? null);
      setNotice(
        result.approval_id
          ? `Publish staged for approval ${result.approval_id}.`
          : "Submission is already published.",
      );
      await refreshQueue();
      if (selectedId) await selectAssessment(selectedId);
      setSubmission(result.submission);
    });
  }

  const unresolved = submission ? unresolvedAnswers(submission) : [];
  const approvalHref = gradingApprovalHref(approvalId);

  return (
    <section>
      <PageHeader
        title="Grading desk"
        subtitle="Assessment → evidence → moderation → approval-gated publish. Alef is optional."
        actions={
          <>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => {
                void refreshAssessments();
                void refreshQueue();
              }}
            >
              Refresh
            </button>
            <button type="button" className="btn" onClick={() => setShowCreate((value) => !value)}>
              {showCreate ? "Close form" : "New assessment"}
            </button>
          </>
        }
      />
      {error ? <ErrorState error={error} onRetry={() => void refreshAssessments()} /> : null}
      {notice ? <p className="state state-success">{notice}</p> : null}

      {showCreate ? (
        <section className="card" data-testid="grading-assessment-create">
          <h2>Create assessment</h2>
          <div className="form-row">
            <label>
              Title
              <input value={title} onChange={(event) => setTitle(event.target.value)} />
            </label>
            <label>
              Subject
              <input value={subject} onChange={(event) => setSubject(event.target.value)} />
            </label>
            <label>
              Grade
              <input value={gradeLevel} inputMode="numeric" onChange={(event) => setGradeLevel(event.target.value)} />
            </label>
            <label>
              Curriculum
              <select value={track} onChange={(event) => setTrack(event.target.value)}>
                <option value="IGCSE">IGCSE / British</option>
                <option value="IB">IB</option>
                <option value="CBSE">CBSE</option>
                <option value="MoE">MoE</option>
              </select>
            </label>
            <label>
              Grade boundaries
              <input value={boundaries} onChange={(event) => setBoundaries(event.target.value)} />
            </label>
          </div>
          <label>
            Questions (JSON)
            <textarea
              rows={14}
              value={questionsText}
              onChange={(event) => setQuestionsText(event.target.value)}
            />
          </label>
          <button type="button" className="btn" disabled={busy} onClick={() => void createAssessment()}>
            Create assessment
          </button>
        </section>
      ) : null}

      <div className="grid-2">
        <section className="card" data-testid="grading-assessment">
          <h2>Assessments</h2>
          {assessments.length === 0 ? (
            <EmptyState title="No assessments" detail="Create one to start grading." />
          ) : (
            <ul className="grading-list">
              {assessments.map((item) => (
                <li key={item.assessment_id}>
                  <button
                    type="button"
                    className={`btn btn-ghost${item.assessment_id === selectedId ? " active" : ""}`}
                    onClick={() => void selectAssessment(item.assessment_id)}
                  >
                    <strong>{item.title}</strong>
                    <span className="muted">
                      {item.subject} · Grade {item.grade_level} · {item.curriculum_track} ·{" "}
                      {item.total_marks} marks
                    </span>
                    <StatusBadge tone={item.status === "ACTIVE" ? "good" : "neutral"}>
                      {item.status}
                    </StatusBadge>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card" data-testid="grading-queue">
          <h2>Moderation queue</h2>
          <p className="muted">{queue.length} submission(s) need a human decision.</p>
          {queue.length === 0 ? (
            <EmptyState title="Queue clear" detail="No submission is waiting for moderation." />
          ) : (
            <ul className="grading-list">
              {queue.map((item) => (
                <li key={item.submission_id}>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => void selectSubmission(item.submission_id)}
                  >
                    <strong>Submission {item.submission_id}</strong>
                    <span className="muted">
                      {item.percentage ?? "—"}% · {item.review_reasons.map(reviewReasonLabel).join(", ") || "review"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {assessment ? (
        <section className="card" data-testid="grading-assessment-detail">
          <h2>
            {assessment.title} · {assessment.subject}
          </h2>
          <div className="stat-row">
            <StatTile label="Total marks" value={assessment.total_marks} />
            <StatTile label="Questions" value={assessment.questions?.length ?? 0} />
            <StatTile label="Submissions" value={submissions.length} />
            <StatTile
              label="Review"
              value={submissions.filter((row) => row.requires_human_review).length}
            />
          </div>
          <p className="muted">
            Boundaries:{" "}
            {Object.entries(assessment.grade_boundaries)
              .map(([label, value]) => `${label} ${value}%`)
              .join(" · ") || "none"}
          </p>
          <div className="form-row">
            <label>
              Ingest typed submission · student id
              <input value={ingestStudent} inputMode="numeric" onChange={(event) => setIngestStudent(event.target.value)} />
            </label>
            <label>
              Answers (JSON)
              <textarea rows={3} value={ingestAnswers} onChange={(event) => setIngestAnswers(event.target.value)} />
            </label>
            <button type="button" className="btn" disabled={busy} onClick={() => void ingestTyped()}>
              Ingest
            </button>
          </div>
          <details>
            <summary>CSV import</summary>
            <textarea
              rows={5}
              value={csvText}
              placeholder="student_id,external_submission_id,question_no,response_text"
              onChange={(event) => setCsvText(event.target.value)}
            />
            <button type="button" className="btn" disabled={busy || !csvText.trim()} onClick={() => void importCsv()}>
              Import CSV
            </button>
          </details>

          <h3>Questions and mark scheme</h3>
          <DataTable
            rows={assessment.questions ?? []}
            rowKey={(row) => String(row.question_no)}
            columns={[
              { key: "question_no", header: "#" },
              { key: "question_type", header: "Type" },
              {
                key: "prompt",
                header: "Prompt",
                render: (row) => truncate(row.prompt, 90),
              },
              { key: "max_marks", header: "Marks" },
              {
                key: "cognitive_dimension",
                header: "Dimension",
                render: (row) => row.cognitive_dimension ?? "—",
              },
              {
                key: "criteria",
                header: "Rubric",
                render: (row) => row.rubric?.criteria?.length ?? 0,
              },
            ]}
            rowDetail={(row) => (
              <JsonBlock
                label={`Q${row.question_no} answer key and rubric`}
                value={{ answer_key: row.answer_key, rubric: row.rubric }}
              />
            )}
          />

          <h3>Submissions</h3>
          <DataTable
            rows={submissions}
            rowKey={(row) => String(row.submission_id)}
            empty="No submissions yet."
            columns={[
              { key: "submission_id", header: "Submission" },
              { key: "student_id", header: "Candidate ref" },
              {
                key: "status",
                header: "Status",
                render: (row) => (
                  <StatusBadge tone={submissionStatusTone(row.status)}>{row.status}</StatusBadge>
                ),
              },
              { key: "percentage", header: "%" },
              {
                key: "confidence",
                header: "Confidence",
                render: (row) => (
                  <span className={`badge badge-${confidenceTone(row.confidence)}`}>
                    {row.confidence === null || row.confidence === undefined
                      ? "—"
                      : Math.round(row.confidence * 100)}
                  </span>
                ),
              },
              {
                key: "reasons",
                header: "Review",
                render: (row) => row.review_reasons.map(reviewReasonLabel).join(", ") || "—",
              },
            ]}
            rowDetail={(row) => (
              <button type="button" className="btn" onClick={() => void selectSubmission(row.submission_id)}>
                Open submission {row.submission_id}
              </button>
            )}
          />
        </section>
      ) : null}

      {submission ? (
        <section className="card" data-testid="grading-submission">
          <h2>Submission {submission.submission_id}</h2>
          <div className="stat-row">
            <StatTile
              label="Status"
              value={<StatusBadge tone={submissionStatusTone(submission.status)}>{submission.status}</StatusBadge>}
            />
            <StatTile
              label="Score"
              value={`${submission.total_score ?? "—"} / ${submission.max_score ?? "—"}`}
              detail={`${submission.percentage ?? "—"}%`}
            />
            <StatTile
              label="Grade"
              value={submission.final_grade ?? boundaryLabel(submission.percentage, assessment?.grade_boundaries) ?? "—"}
            />
            <StatTile
              label="Confidence"
              value={
                submission.confidence === null || submission.confidence === undefined
                  ? "—"
                  : `${Math.round(submission.confidence * 100)}%`
              }
            />
          </div>
          <p className="muted">Candidate ref: {submission.candidate_ref ?? "—"}</p>
          {submission.grade_submission ? (
            <p className="muted">
              Gradebook row {submission.grade_submission.submission_id} · source{" "}
              {submission.grade_submission.source_system} ·{" "}
              {submission.grade_submission.anomaly_status}
            </p>
          ) : null}
          {submission.review_reasons.length ? (
            <p>
              {submission.review_reasons.map((reason) => (
                <span key={reason} className="badge badge-warning">
                  {reviewReasonLabel(reason)}
                </span>
              ))}
            </p>
          ) : null}
          {submission.anomaly_reasons.length ? (
            <p>
              {submission.anomaly_reasons.map((reason) => (
                <span key={reason} className="badge badge-critical">
                  {reason.replaceAll("_", " ").toLowerCase()}
                </span>
              ))}
            </p>
          ) : null}
          {submission.status === "PENDING_APPROVAL" ? (
            <p>
              Publish is staged.{" "}
              {approvalHref ? (
                <Link to={approvalHref} data-testid="grading-approval-link">
                  Open approval {approvalId}
                </Link>
              ) : (
                <Link to="/approvals">Open the approval inbox</Link>
              )}
            </p>
          ) : null}
          <div className="page-actions">
            <button type="button" className="btn" disabled={busy} onClick={() => void grade(false)}>
              Grade
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => void grade(true)}>
              Force re-grade
            </button>
            <button
              type="button"
              className="btn"
              data-testid="grading-publish"
              disabled={busy || unresolved.length > 0 || submission.status === "PUBLISHED"}
              onClick={() => void publish()}
            >
              {unresolved.length > 0
                ? `Resolve ${unresolved.length} answer(s) to publish`
                : "Stage publish approval"}
            </button>
          </div>

          <h3>Per-question evidence</h3>
          {submission.answers.length === 0 ? (
            <EmptyState title="No answers" />
          ) : (
            submission.answers.map((answer) => (
              <AnswerCard key={answer.answer_id} answer={answer} busy={busy} onReview={review} />
            ))
          )}

          <h3>Runs</h3>
          <DataTable
            rows={submission.runs}
            rowKey={(row) => row.run_id}
            empty="No grading run yet."
            columns={[
              { key: "run_id", header: "Run" },
              { key: "status", header: "Status" },
              { key: "engine", header: "Engine" },
              { key: "llm_calls", header: "Model calls" },
              { key: "latency_ms", header: "Latency ms" },
              { key: "evidence_hash", header: "Evidence hash" },
            ]}
          />

          <h3>Review history</h3>
          <DataTable
            rows={submission.reviews}
            rowKey={(row) => String(row.review_id)}
            empty="No human review recorded yet."
            columns={[
              { key: "review_id", header: "Review" },
              { key: "answer_id", header: "Answer" },
              { key: "decision", header: "Decision" },
              { key: "previous_score", header: "From" },
              { key: "new_score", header: "To" },
              { key: "reviewer", header: "Reviewer" },
              { key: "reason", header: "Reason" },
            ]}
          />
        </section>
      ) : null}

      {analytics ? (
        <section className="card" data-testid="grading-analytics">
          <h2>Analytics</h2>
          <p className="muted">
            Aggregate only · no student names · {analytics.total_submissions} submission(s).
          </p>
          <div className="stat-row">
            {Object.entries(analytics.submission_counts).map(([status, count]) => (
              <StatTile key={status} label={status} value={count} />
            ))}
            {Object.keys(analytics.submission_counts).length === 0 ? (
              <StatTile label="Submissions" value={0} />
            ) : null}
          </div>
          <div className="grid-2">
            <div>
              <h3>Score distribution</h3>
              <DataTable
                rows={Object.entries(analytics.score_buckets).map(([bucket, count]) => ({ bucket, count }))}
                rowKey={(row) => row.bucket}
                columns={[
                  { key: "bucket", header: "Bucket" },
                  { key: "count", header: "Submissions" },
                ]}
              />
            </div>
            <div>
              <h3>Review reasons</h3>
              <DataTable
                rows={Object.entries(analytics.review_reasons).map(([reason, count]) => ({ reason, count }))}
                rowKey={(row) => row.reason}
                empty="No review reasons."
                columns={[
                  { key: "reason", header: "Reason", render: (row) => reviewReasonLabel(row.reason) },
                  { key: "count", header: "Count" },
                ]}
              />
            </div>
          </div>
          <h3>Question difficulty</h3>
          <DataTable
            rows={analytics.questions}
            rowKey={(row) => String(row.question_no)}
            columns={[
              { key: "question_no", header: "#" },
              { key: "question_type", header: "Type" },
              { key: "average_pct", header: "Average %" },
              {
                key: "review_rate",
                header: "Review rate",
                render: (row) => `${Math.round(row.review_rate * 100)}%`,
              },
              {
                key: "blank_rate",
                header: "Blank rate",
                render: (row) => `${Math.round(row.blank_rate * 100)}%`,
              },
            ]}
          />
          <h3>Rubric gaps</h3>
          <DataTable
            rows={analytics.rubric_gaps}
            rowKey={(row) => row.criterion_id}
            empty="No rubric gaps detected."
            columns={[
              { key: "criterion_id", header: "Criterion" },
              { key: "criterion", header: "Description" },
              { key: "attempts", header: "Attempts" },
              {
                key: "evidence_coverage",
                header: "Evidence coverage",
                render: (row) => `${Math.round(row.evidence_coverage * 100)}%`,
              },
              {
                key: "awarded_ratio",
                header: "Awarded ratio",
                render: (row) => `${Math.round(row.awarded_ratio * 100)}%`,
              },
            ]}
          />
        </section>
      ) : null}

      {busy ? <Loading label="Working…" /> : null}
    </section>
  );
}
