import { useState } from "react";
import { api } from "../api/client";
import type { AuditEntry } from "../api/types";
import { ApprovalList } from "../components/ApprovalList";
import { ApprovalRejections } from "../components/ApprovalRejections";
import {
  DataTable,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  Section,
} from "../components/Ui";
import { useAsync } from "../lib/useAsync";

export function Approvals() {
  const [nonce, setNonce] = useState(0);
  return (
    <div className="page">
      <PageHeader
        title="Approval inbox"
        subtitle="Every mutation is halted here until a named human approves or rejects it."
        actions={
          <button type="button" className="btn" onClick={() => setNonce((value) => value + 1)}>
            Refresh
          </button>
        }
      />
      <ApprovalList onChanged={() => setNonce((value) => value + 1)} refreshToken={nonce} />
      <Section title="Rejected" defaultOpen>
        <p className="muted">
          A rejection keeps the reviewer's note. Re-staging stages the same action
          again as a pending row; it does not send, approve or execute anything.
        </p>
        <ApprovalRejections
          refreshToken={nonce}
          onChanged={() => setNonce((value) => value + 1)}
        />
      </Section>
      <Section
        title="Audit trail"
        summary="Who approved what, which side effect ran, and which requests were refused"
        defaultOpen={false}
        testId="approvals-audit"
      >
        <AuditTable key={nonce} />
      </Section>
    </div>
  );
}

export function Audit() {
  return (
    <div className="page">
      <PageHeader
        title="Audit log"
        subtitle="Who approved what, which side effect ran, and which requests were refused."
      />
      <AuditTable withFilters />
    </div>
  );
}

function AuditTable({ withFilters = false }: { withFilters?: boolean }) {
  const [schoolId, setSchoolId] = useState("");
  const [since, setSince] = useState("");
  const [limit, setLimit] = useState(100);
  const [nonce, setNonce] = useState(0);
  const { data, error, loading } = useAsync(
    () => api.auditLog({ school_id: schoolId || undefined, since: since || undefined, limit }),
    [nonce, schoolId, since, limit],
  );

  return (
    <div>
      {withFilters ? (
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
            Since
            <input
              type="date"
              value={since}
              onChange={(event) => setSince(event.target.value)}
            />
          </label>
          <label>
            Limit
            <input
              type="number"
              min="1"
              max="500"
              value={limit}
              onChange={(event) => setLimit(Number(event.target.value))}
            />
          </label>
          <button type="submit" className="btn btn-primary">
            Query log
          </button>
        </form>
      ) : null}
      {loading ? <Loading label="Reading audit entries…" /> : null}
      {error ? <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} /> : null}
      {data ? (
        <DataTable<AuditEntry>
          columns={[
            { key: "timestamp", header: "Time" },
            { key: "action", header: "Action" },
            { key: "outcome", header: "Outcome" },
            { key: "actor", header: "Actor" },
            { key: "school_id", header: "School" },
            {
              key: "detail",
              header: "Detail",
              render: (row) => <JsonBlock value={row.detail ?? {}} label="View detail" />,
            },
          ]}
          rows={data.entries}
          rowKey={(row, index) => String(row.event_id ?? row.id ?? index)}
          empty="No audit entries for this filter."
          caption={`${data.count} entries for ${data.school_id}`}
        />
      ) : null}
    </div>
  );
}
