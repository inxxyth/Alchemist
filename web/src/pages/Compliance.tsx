import { useState } from "react";
import { api } from "../api/client";
import type { ComplianceResponse, ComplianceViolation } from "../api/types";
import { ApprovalList } from "../components/ApprovalList";
import {
  DataTable,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatTile,
  StatusBadge,
} from "../components/Ui";
import { formatPercent, humanize, riskTone } from "../lib/format";

export function Compliance() {
  const [emirate, setEmirate] = useState("");
  const [grade, setGrade] = useState("");
  const [maxStudents, setMaxStudents] = useState(50);
  const [result, setResult] = useState<ComplianceResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const payload: Record<string, unknown> = { max_students: maxStudents };
      if (emirate.trim()) payload.emirate = emirate.trim();
      if (grade) payload.grade_level = Number(grade);
      setResult(await api.compliance(payload));
    } catch (problem) {
      setError(problem);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="page">
      <PageHeader
        title="Compliance and safeguarding"
        subtitle="Evidence-backed risk queue. Every parent letter remains a draft until a human approves it."
      />
      <form className="form-row" onSubmit={submit}>
        <label>
          Emirate
          <input
            value={emirate}
            placeholder="Dubai"
            onChange={(event) => setEmirate(event.target.value)}
          />
        </label>
        <label>
          Grade
          <input
            type="number"
            min="1"
            max="12"
            value={grade}
            onChange={(event) => setGrade(event.target.value)}
          />
        </label>
        <label>
          Max students
          <input
            type="number"
            min="1"
            max="500"
            value={maxStudents}
            onChange={(event) => setMaxStudents(Number(event.target.value))}
          />
        </label>
        <button type="submit" className="btn btn-primary" disabled={loading}>
          {loading ? "Scanning…" : "Run compliance scan"}
        </button>
      </form>
      {error ? <ErrorState error={error} /> : null}
      {loading ? <Loading label="Evaluating students against policy…" /> : null}
      {result ? (
        <>
          <section className="stat-grid">
            <StatTile label="Students scanned" value={result.total_students} />
            <StatTile
              label="Violations"
              value={result.violations.length}
              tone={result.violations.length > 0 ? "serious" : "good"}
            />
            <StatTile label="Parent drafts" value={result.parent_notifications.length} />
            <StatTile label="Policy citations" value={result.policy_citations.length} />
          </section>
          <p className="summary">{result.summary}</p>
          <div className="split">
            <section className="card">
              <h2>Risk queue</h2>
              <DataTable<ComplianceViolation>
                columns={[
                  {
                    key: "student_name",
                    header: "Student",
                    render: (row) => (
                      <span>
                        <strong>{row.student_name}</strong>
                        <small className="block">Grade {row.grade_level} · {row.emirate}</small>
                      </span>
                    ),
                  },
                  {
                    key: "risk_type",
                    header: "Risk",
                    render: (row) => (
                      <StatusBadge tone={riskTone(row.risk_type)}>
                        {humanize(row.risk_type)}
                      </StatusBadge>
                    ),
                  },
                  {
                    key: "detail",
                    header: "Evidence",
                    render: (row) => (
                      <span className="evidence">
                        <span>Vaccination: {row.risk_detail.vaccination_status ?? "—"}</span>
                        <span>Attendance: {formatPercent(row.risk_detail.attendance_rate)}</span>
                        <span>Fee overdue: {row.risk_detail.max_days_overdue ?? 0} days</span>
                      </span>
                    ),
                  },
                  {
                    key: "clause",
                    header: "Governing clause",
                    render: (row) => (
                      <span>
                        {row.governing_clause.heading ?? row.governing_clause.policy_title ?? "—"}
                        <small className="block">
                          {row.governing_clause.clause_number ?? ""}{" "}
                          {row.governing_clause.source_file ?? ""}
                        </small>
                      </span>
                    ),
                  },
                ]}
                rows={result.violations}
                rowKey={(row) => `${row.student_id}-${row.risk_type}`}
                empty="No policy violations in this cohort."
              />
            </section>
            <section className="card">
              <h2>Parent letter drafts</h2>
              <p className="muted">
                Drafts stay staged. Approve a CREATE_LEAVE_REQUEST or notification action
                in the queue before anything is sent.
              </p>
              {result.parent_notifications.length === 0 ? (
                <p className="muted">No drafts generated.</p>
              ) : (
                <ul className="stack">
                  {result.parent_notifications.map((draft, index) => (
                    <li key={index}>
                      <JsonBlock value={draft} label={`Draft ${index + 1}`} />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
          <section className="card">
            <h2>Policy citations</h2>
            <ul className="stack">
              {result.policy_citations.map((citation, index) => (
                <li key={index}>
                  <JsonBlock value={citation} label={`Citation ${index + 1}`} />
                </li>
              ))}
            </ul>
          </section>
        </>
      ) : null}
      <section className="card">
        <h2>Approval queue</h2>
        <ApprovalList compact />
      </section>
    </div>
  );
}
