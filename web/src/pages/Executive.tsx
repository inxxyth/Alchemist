import { useState } from "react";
import { api } from "../api/client";
import type { ExecutiveResponse } from "../api/types";
import {
  DataTable,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatusBadge,
} from "../components/Ui";
import { humanize } from "../lib/format";

export function Executive() {
  const [query, setQuery] = useState("");
  const [role, setRole] = useState("principal");
  const [result, setResult] = useState<ExecutiveResponse | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    try {
      setResult(await api.executive({ query, role }));
    } catch (problem) {
      setError(problem);
    } finally {
      setLoading(false);
    }
  }

  const sufficiency = (result?.data_sufficiency ?? "").toLowerCase();
  const refused =
    Boolean(result?.status?.toLowerCase().includes("refus")) ||
    (Boolean(result) && sufficiency !== "sufficient");

  return (
    <div className="page">
      <PageHeader
        title="Executive co-pilot"
        subtitle="Graph-grounded answers with citations. Insufficient evidence produces a refusal, never an invented answer."
      />
      <form className="card form-stack" onSubmit={submit}>
        <label>
          Question
          <textarea
            required
            minLength={10}
            rows={4}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="How many highschoolers do we have from 9th to 12th? / Is there 7th Grade in this school?"
          />
        </label>
        <div className="form-row">
          <label>
            Role
            <select value={role} onChange={(event) => setRole(event.target.value)}>
              <option value="principal">Principal</option>
              <option value="coo">Chief operating officer</option>
            </select>
          </label>
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? "Retrieving evidence…" : "Ask"}
          </button>
        </div>
      </form>
      {error ? <ErrorState error={error} /> : null}
      {loading ? <Loading label="Querying the knowledge graph…" /> : null}
      {result ? (
        <>
          <section className={`card answer${refused ? " answer-refused" : ""}`}>
            <div className="answer-head">
              <h2>{refused ? "Insufficient evidence" : "Answer"}</h2>
              <StatusBadge tone={refused ? "warning" : "good"}>
                {humanize(result.data_sufficiency)}
              </StatusBadge>
            </div>
            {refused && result.refusal_reason ? (
              <p className="refusal">{result.refusal_reason}</p>
            ) : null}
            <p className="answer-text">{result.answer}</p>
            <p className="muted">
              Interpreted intents: {result.interpreted_intents.map(humanize).join(", ") || "—"}
            </p>
            {result.evidence_sources.length ? (
              <p className="button-row">
                <span className="muted">Evidence sources:</span>
                {result.evidence_sources.map((source) => (
                  <StatusBadge key={source} tone="good">
                    {source}
                  </StatusBadge>
                ))}
              </p>
            ) : null}
          </section>
          <section className="card">
            <h2>Roster evidence (PostgreSQL)</h2>
            {result.sql_evidence.length === 0 ? (
              <p className="muted">
                No roster count was needed for this question.
              </p>
            ) : (
              <DataTable
                columns={[
                  { key: "scope", header: "Scope" },
                  { key: "student_count", header: "Active students" },
                  { key: "metric", header: "Metric" },
                  { key: "source", header: "Source" },
                ]}
                rows={result.sql_evidence}
                rowKey={(row) => `${row.source}-${row.grade_level}`}
                caption={`Live active roster for school ${result.sql_evidence[0]?.school_id ?? "—"}`}
              />
            )}
          </section>
          <div className="split">
            <section className="card">
              <h2>Graph evidence</h2>
              {result.graph_evidence.length === 0 ? (
                <p className="muted">
                  No risk-to-policy graph paths were returned for this question.
                </p>
              ) : (
                <ul className="stack">
                  {result.graph_evidence.map((item, index) => (
                    <li key={index}>
                      <JsonBlock value={item} label={`Evidence ${index + 1}`} />
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section className="card">
              <h2>Citations</h2>
              {result.citations.length === 0 ? (
                <p className="muted">No policy citations returned.</p>
              ) : (
                <ul className="stack">
                  {result.citations.map((citation, index) => (
                    <li key={index}>
                      <JsonBlock value={citation} label={`Citation ${index + 1}`} />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      ) : null}
    </div>
  );
}
