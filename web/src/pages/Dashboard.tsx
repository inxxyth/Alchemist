import { useState } from "react";
import { api } from "../api/client";
import type { RoiResponse, SisStatus } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ApprovalList } from "../components/ApprovalList";
import { DataTable, ErrorState, Loading, PageHeader, StatTile, StatusBadge } from "../components/Ui";
import { formatMoney, formatTimestamp, humanize } from "../lib/format";
import { useAsync } from "../lib/useAsync";

interface DashboardData {
  health: Awaited<ReturnType<typeof api.health>>;
  sis: SisStatus;
  roi: RoiResponse;
}

export function Dashboard() {
  const { user } = useAuth();
  const canApprove = Boolean(user?.permissions.includes("approvals"));
  const [nonce, setNonce] = useState(0);
  const { data, error, loading } = useAsync<DashboardData>(async () => {
    const [health, sis, roi] = await Promise.all([api.health(), api.sisStatus(), api.roi()]);
    return { health, sis, roi };
  }, [nonce]);

  const sync = data?.sis.sync;
  const syncedRows = Object.values(sync?.rows_in_last_sync ?? {}).reduce(
    (total, count) => total + Number(count || 0),
    0,
  );
  const syncState = sync?.dead_letter
    ? "Dead letter"
    : sync?.last_error
      ? "Failed"
      : sync?.last_success_at
        ? "Healthy"
        : "Never run";
  const syncTone = sync?.dead_letter || sync?.last_error
    ? "critical"
    : (sync?.failures ?? 0) > 0
      ? "warning"
      : sync?.last_success_at
        ? "good"
        : "warning";

  return (
    <div className="page">
      <PageHeader
        title="Operations dashboard"
        subtitle="Connector health, automation return, and the human approval queue."
        actions={
          <button type="button" className="btn" onClick={() => setNonce((value) => value + 1)}>
            Refresh
          </button>
        }
      />
      {loading ? <Loading label="Loading live systems…" /> : null}
      {error ? (
        <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} />
      ) : null}
      {data ? (
        <>
          <section className="stat-grid" aria-label="System status">
            <StatTile
              label="API"
              value={data.health.status}
              detail={<StatusBadge tone={data.health.status === "healthy" ? "good" : "critical"}>{data.health.status}</StatusBadge>}
            />
            <StatTile
              label="PostgreSQL"
              value={data.health.postgres}
              detail={<StatusBadge tone={data.health.postgres === "connected" ? "good" : "critical"}>{data.health.postgres}</StatusBadge>}
            />
            <StatTile
              label="Neo4j"
              value={data.health.neo4j}
              detail={<StatusBadge tone={data.health.neo4j === "connected" ? "good" : "critical"}>{data.health.neo4j}</StatusBadge>}
            />
            <StatTile
              label="SIS sync"
              value={syncState}
              detail={<StatusBadge tone={syncTone}>{sync?.failures ? `${sync.failures} failures` : syncState}</StatusBadge>}
            />
            <StatTile
              label="Last sync"
              value={formatTimestamp(sync?.last_success_at)}
              detail={`${syncedRows} rows · watermark ${sync?.watermark ?? "—"}`}
            />
            <StatTile
              label="Automation events"
              value={data.roi.event_count}
              detail={`Engagement ${data.roi.engagement_id}`}
            />
          </section>

          <div className="split">
            <section className="card">
              <h2>Connector write status</h2>
              <p className="muted">
                Source: <code>/api/v1/sis/status</code>. A false table means the adapter
                cannot write that entity.
              </p>
              <DataTable
                columns={[
                  { key: "table", header: "Table" },
                  {
                    key: "ready",
                    header: "Writable",
                    render: (row) => (
                      <StatusBadge tone={row.ready ? "good" : "critical"}>
                        {row.ready ? "yes" : "no"}
                      </StatusBadge>
                    ),
                  },
                ]}
                rows={Object.entries(data.sis.tables).map(([table, ready]) => ({ table, ready }))}
                rowKey={(row) => row.table}
              />
              {sync ? (
                <dl className="kv">
                  <div>
                    <dt>Connector</dt>
                    <dd>{sync.connector} · {sync.school_id}</dd>
                  </div>
                  <div>
                    <dt>Last success</dt>
                    <dd>{formatTimestamp(sync.last_success_at)}</dd>
                  </div>
                  <div>
                    <dt>Failures</dt>
                    <dd>{sync.failures ?? 0}</dd>
                  </div>
                  {sync.last_error ? (
                    <div>
                      <dt>Last error</dt>
                      <dd role="alert">{sync.last_error}</dd>
                    </div>
                  ) : null}
                  {sync.dead_letter ? (
                    <div>
                      <dt>Dead letter</dt>
                      <dd role="alert">
                        {String(sync.dead_letter.last_error ?? "sync stopped after repeated failures")}
                      </dd>
                    </div>
                  ) : null}
                </dl>
              ) : null}
            </section>

            <section className="card">
              <h2>ROI report</h2>
              <dl className="kv">
                {Object.entries(data.roi.totals).map(([key, value]) => (
                  <div key={key}>
                    <dt>{humanize(key)}</dt>
                    <dd>
                      {typeof value === "number" && /cost|value|saved|aed/i.test(key)
                        ? formatMoney(value, data.roi.currency)
                        : String(value)}
                    </dd>
                  </div>
                ))}
              </dl>
              <p className="muted">{data.roi.scope_note}</p>
              <details className="json-block">
                <summary>Method and assumptions</summary>
                <pre>{data.roi.method}</pre>
              </details>
            </section>
          </div>

          {canApprove ? (
            <section className="card">
              <h2>Pending approvals</h2>
              <ApprovalList compact />
            </section>
          ) : (
            <p className="muted">
              The human approval queue is available to principals, administrators,
              and approvers.
            </p>
          )}
        </>
      ) : null}
    </div>
  );
}
