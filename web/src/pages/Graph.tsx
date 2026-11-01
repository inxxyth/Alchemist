import { useState } from "react";
import { api } from "../api/client";
import { GraphView } from "../components/GraphView";
import { ErrorState, Loading, PageHeader } from "../components/Ui";
import { useAsync } from "../lib/useAsync";

export function Graph() {
  const [schoolId, setSchoolId] = useState("");
  const [limit, setLimit] = useState(150);
  const [nonce, setNonce] = useState(0);
  const { data, error, loading } = useAsync(
    () => api.graphPaths(schoolId || undefined, limit),
    [nonce, schoolId, limit],
  );

  return (
    <div className="page">
      <PageHeader
        title="Knowledge graph"
        subtitle="Students, risk flags and the policy standards that address them."
        actions={
          <button type="button" className="btn" onClick={() => setNonce((value) => value + 1)}>
            Refresh
          </button>
        }
      />
      <form
        className="form-row"
        onSubmit={(event) => {
          event.preventDefault();
          setNonce((value) => value + 1);
        }}
      >
        <label>
          School ID
          <input value={schoolId} onChange={(event) => setSchoolId(event.target.value)} />
        </label>
        <label>
          Edge limit
          <input
            type="number"
            min="1"
            max="500"
            value={limit}
            onChange={(event) => setLimit(Number(event.target.value))}
          />
        </label>
        <button type="submit" className="btn btn-primary">
          Load graph
        </button>
      </form>
      {loading ? <Loading label="Loading graph paths…" /> : null}
      {error ? <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} /> : null}
      {data ? (
        <section className="card">
          <p className="muted">
            {data.nodes.length} nodes · {data.edges.length} edges · school {data.school_id}
          </p>
          <GraphView nodes={data.nodes} edges={data.edges} />
        </section>
      ) : null}
    </div>
  );
}
