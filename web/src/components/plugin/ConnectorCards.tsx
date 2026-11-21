// Day 14 Overview cards: per-person connector health and the read-only inbox.
//
// Neither card can connect, revoke, send or approve.  The health card reads the
// rows already in the Overview payload; the inbox card asks the connector API
// for the authenticated person's own mailbox preview.  A blocked read keeps its
// exact reason and links to Settings → Connectors.

import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  connectorDetail,
  connectorName,
  connectorStatusLabel,
  connectorTone,
  healthRows,
  inboxBlocked,
  inboxCountLabel,
  inboxDetail,
  inboxItems,
} from "../../lib/connectors";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { StatusBadge } from "../Ui";

export function ConnectorHealthCard({ rows }: { rows?: unknown }) {
  const { locale, t } = useLocale();
  const items = healthRows(rows);
  return (
    <article
      className="card alan-card alan-connector-health"
      data-testid="alan-connector-health"
      aria-labelledby="alan-connector-health-title"
    >
      <h2 id="alan-connector-health-title">{t("connectorHealthTitle")}</h2>
      <p className="muted">{t("connectorHealthDetail")}</p>
      {items.length === 0 ? (
        <p className="muted">{t("connectorUnavailable")}</p>
      ) : (
        <ul className="alan-connector-health-list">
          {items.map((row) => (
            <li
              key={row.connector}
              className="alan-connector-health-row"
              data-testid="alan-connector-health-row"
              data-connector={row.connector}
            >
              <div className="alan-case-head">
                <span className="alan-case-title">
                  {connectorName(row, locale)}
                </span>
                <StatusBadge tone={connectorTone(row.status)}>
                  {connectorStatusLabel(row.status, locale)}
                </StatusBadge>
              </div>
              {connectorDetail(row) ? (
                <span className="alan-case-meta">{connectorDetail(row)}</span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      <Link className="btn btn-ghost" to="/connectors">
        {t("connectorManage")}
      </Link>
    </article>
  );
}

export function InboxCard() {
  const { locale, t } = useLocale();
  const state = useAsync(() => api.connectorInbox(5), []);
  const data = state.data;
  const items = inboxItems(data);

  return (
    <article
      className="card alan-card alan-inbox"
      data-testid="alan-inbox"
      aria-labelledby="alan-inbox-title"
    >
      <h2 id="alan-inbox-title">{t("connectorInboxTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("connectorLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("connectorUnavailable")}</p>
      ) : inboxBlocked(data) ? (
        <>
          <p className="muted" data-testid="alan-inbox-blocked">
            {t("connectorInboxBlocked")}
          </p>
          {inboxDetail(data) ? (
            <p className="muted">{inboxDetail(data)}</p>
          ) : null}
          <Link className="btn btn-ghost" to="/connectors">
            {t("connectorManage")}
          </Link>
        </>
      ) : (
        <>
          <p className="muted">
            {inboxCountLabel(items.length, locale)}
            {data?.source
              ? ` · ${t("connectorInboxSource", { source: data.source })}`
              : ""}
          </p>
          {items.length === 0 ? (
            <p className="muted">{t("connectorInboxEmpty")}</p>
          ) : (
            <ul className="alan-inbox-list">
              {items.map((item) => (
                <li
                  key={item.external_id}
                  className="alan-inbox-item"
                  data-testid="alan-inbox-item"
                >
                  <span className="alan-inbox-summary">{item.summary}</span>
                  <span className="alan-case-meta">
                    {formatAsOf(item.occurred_at)}
                    {item.labels.length > 0
                      ? ` · ${item.labels.join(" · ")}`
                      : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="muted">{t("connectorInboxReadOnly")}</p>
        </>
      )}
    </article>
  );
}
