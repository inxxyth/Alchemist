// Day 14 — Settings → Connectors.
//
// One row per connector for the authenticated staff member.  Connect/revoke
// only record this person's own account pointer; there is no token field, no
// send button and no draft button.  Health is re-read after every action.

import { useState } from "react";
import { api } from "../../api/client";
import {
  connectorDetail,
  connectorName,
  connectorRows,
  connectorStatusLabel,
  connectorTone,
  isConnected,
  type ConnectorHealthRow,
} from "../../lib/connectors";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { ErrorState, Loading, StatusBadge, Token } from "../Ui";

function ConnectorRow({
  row,
  busy,
  onConnect,
  onRevoke,
}: {
  row: ConnectorHealthRow;
  busy: boolean;
  onConnect: () => void;
  onRevoke: () => void;
}) {
  const { locale, t } = useLocale();
  const connected = isConnected(row);
  const detail = connectorDetail(row);
  return (
    <article
      className="card alan-card alan-connector-row"
      data-testid="alan-connector-row"
      data-connector={row.connector}
    >
      <div className="alan-connector-head">
        <h2>{connectorName(row, locale)}</h2>
        <StatusBadge tone={connectorTone(row.status)}>
          {connectorStatusLabel(row.status, locale)}
        </StatusBadge>
      </div>

      <p className="muted">
        {connected ? t("connectorAccountActive") : t("connectorNoAccount")}
      </p>
      {detail ? <p className="muted">{detail}</p> : null}

      {row.scopes && row.scopes.length > 0 ? (
        <p className="muted alan-connector-scopes">
          <strong>{t("connectorScopes")}:</strong>{" "}
          <Token label="connector scopes">{row.scopes.join(", ")}</Token>
        </p>
      ) : null}

      <div className="alan-connector-actions">
        <button
          type="button"
          className="btn"
          data-testid="alan-connector-connect"
          disabled={busy}
          onClick={onConnect}
        >
          {connected ? t("connectorReconnect") : t("connectorConnect")}
        </button>
        {connected ? (
          <button
            type="button"
            className="btn btn-ghost"
            data-testid="alan-connector-revoke"
            disabled={busy}
            onClick={onRevoke}
          >
            {t("connectorRevoke")}
          </button>
        ) : null}
      </div>
    </article>
  );
}

export function ConnectorSettings() {
  const { t } = useLocale();
  const [nonce, setNonce] = useState(0);
  const state = useAsync(() => api.connectors(), [nonce]);
  const rows = connectorRows(state.data);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(connector: string, action: () => Promise<unknown>) {
    setBusy(connector);
    setError(null);
    try {
      await action();
      setNonce((value) => value + 1);
    } catch {
      setError(t("connectorActionFailed"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section
      className="alan-connectors"
      data-testid="alan-connectors"
      aria-label={t("connectorSettingsAria")}
    >
      <p className="muted">{t("connectorReadOnlyNote")}</p>
      <p className="muted">{t("connectorHealthDetail")}</p>

      {state.loading ? (
        <Loading label={t("connectorLoading")} />
      ) : state.error ? (
        <ErrorState
          error={state.error}
          onRetry={() => setNonce((value) => value + 1)}
        />
      ) : rows.length === 0 ? (
        <p className="muted">{t("connectorUnavailable")}</p>
      ) : (
        <div className="grid-2 alan-connector-grid">
          {rows.map((row) => (
            <ConnectorRow
              key={row.connector}
              row={row}
              busy={busy === row.connector}
              onConnect={() =>
                void run(row.connector, () =>
                  api.connectConnector(row.connector),
                )
              }
              onRevoke={() =>
                void run(row.connector, () =>
                  api.revokeConnector(row.connector),
                )
              }
            />
          ))}
        </div>
      )}

      {error ? (
        <p className="alan-connector-error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  );
}
