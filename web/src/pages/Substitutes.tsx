import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { SubstituteCandidate, SubstituteResponse } from "../api/types";
import {
  DataTable,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/Ui";
import { formatMoney, humanize } from "../lib/format";

export function Substitutes() {
  const [teacher, setTeacher] = useState("");
  const [leaveDate, setLeaveDate] = useState(new Date().toISOString().slice(0, 10));
  const [subject, setSubject] = useState("Mathematics");
  const [periods, setPeriods] = useState(3);
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<SubstituteResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      setResult(
        await api.substitute({
          teacher_name: teacher,
          leave_date: leaveDate,
          subject_needed: subject,
          periods,
          reason: reason || undefined,
        }),
      );
    } catch (problem) {
      setError(problem);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="page">
      <PageHeader
        title="Staff leave and cover"
        subtitle="Rank internal staff before agency cover. The leave record stays staged until a human approves it."
      />
      <form className="card form-stack" onSubmit={submit}>
        <div className="form-row">
          <label>
            Absent teacher
            <input
              required
              value={teacher}
              onChange={(event) => setTeacher(event.target.value)}
              placeholder="Full name as stored in the SIS"
            />
          </label>
          <label>
            Leave date
            <input
              type="date"
              required
              value={leaveDate}
              onChange={(event) => setLeaveDate(event.target.value)}
            />
          </label>
          <label>
            Subject needed
            <input
              required
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
            />
          </label>
          <label>
            Periods
            <input
              type="number"
              min="1"
              max="8"
              value={periods}
              onChange={(event) => setPeriods(Number(event.target.value))}
            />
          </label>
        </div>
        <label>
          Reason
          <input value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        <button type="submit" className="btn btn-primary" disabled={loading}>
          {loading ? "Ranking cover…" : "Find cover"}
        </button>
      </form>
      {error ? <ErrorState error={error} /> : null}
      {loading ? <Loading label="Ranking available staff by subject match and capacity…" /> : null}
      {result ? (
        <>
          <section className="card recommended">
            <h2>Recommended substitute</h2>
            {result.recommended_substitute ? (
              <div className="recommended-body">
                <div>
                  <strong>{result.recommended_substitute.full_name}</strong>
                  <span className="block muted">{result.recommended_substitute.email}</span>
                  <span className="block">
                    {result.recommended_substitute.recommendation_reason}
                  </span>
                </div>
                <StatusBadge tone={result.recommended_substitute.cover_class === "internal" ? "good" : "warning"}>
                  {humanize(result.recommended_substitute.cover_class)} cover
                </StatusBadge>
                <span>
                  {formatMoney(result.recommended_substitute.day_rate)} day rate ·{" "}
                  {result.recommended_substitute.capacity_remaining} periods free
                </span>
              </div>
            ) : (
              <p className="muted">No eligible substitute matched this subject.</p>
            )}
            <p className="muted">
              Leave and schedule changes are staged as PENDING_HUMAN_APPROVAL.{" "}
              <Link to="/approvals">Open the approval inbox</Link> to commit them.
            </p>
          </section>

          <section className="card">
            <h2>Ranked candidates</h2>
            <DataTable<SubstituteCandidate>
              columns={[
                { key: "full_name", header: "Staff" },
                {
                  key: "subjects",
                  header: "Subjects",
                  render: (row) => row.subjects.slice(0, 3).join(", "),
                },
                { key: "subject_match_rule", header: "Match rule" },
                { key: "capacity_remaining", header: "Capacity left" },
                {
                  key: "day_rate",
                  header: "Day rate",
                  render: (row) => formatMoney(row.day_rate),
                },
                {
                  key: "cover_class",
                  header: "Class",
                  render: (row) => (
                    <StatusBadge tone={row.cover_class === "internal" ? "good" : "warning"}>
                      {humanize(row.cover_class)}
                    </StatusBadge>
                  ),
                },
              ]}
              rows={result.candidates}
              rowKey={(row) => String(row.staff_id)}
              empty="No candidates matched."
            />
          </section>

          <div className="split">
            <section className="card">
              <h2>Staged leave request</h2>
              <JsonBlock value={result.leave_request} label="Leave payload" />
            </section>
            <section className="card">
              <h2>Schedule and notification</h2>
              <JsonBlock value={result.schedule_update} label="Schedule update" />
              <JsonBlock value={result.notification_draft} label="Notification draft" />
            </section>
          </div>
        </>
      ) : null}
    </div>
  );
}
