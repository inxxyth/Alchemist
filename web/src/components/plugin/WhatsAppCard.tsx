// ALAN-1 Day 15 — the WhatsApp Business Overview card.
//
// Read-only by construction: it renders the inbound aggregate, the pending
// approval state and the delivery-receipt counts, and it links to the existing
// approvals page.  There is no send, draft, approve or submit control — the
// only execution path is `POST /api/v1/approvals/{id}/execute`, and staging
// stays on the Attendance page's WhatsApp channel.

import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  draftApprovalId,
  draftPending,
  draftTemplate,
  inboundEmpty,
  inboundIntents,
  inboundLatest,
  inboundTotal,
  receiptAsOf,
  receiptEmpty,
  receiptFresh,
  receiptText,
  receiptRows,
  receiptTone,
  transportReady,
} from "../../lib/whatsapp";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { StatusBadge } from "../Ui";

export function WhatsAppCard() {
  const { locale, t } = useLocale();
  const state = useAsync(() => api.whatsappOverview(), []);
  const data = state.data;

  return (
    <article
      className="card alan-card alan-whatsapp"
      data-testid="alan-whatsapp"
      aria-labelledby="alan-whatsapp-title"
    >
      <h2 id="alan-whatsapp-title">{t("whatsappTitle")}</h2>

      {state.loading ? (
        <p className="muted">{t("connectorLoading")}</p>
      ) : state.error || !data ? (
        <p className="muted">{t("whatsappUnavailable")}</p>
      ) : (
        <>
          <p className="muted">
            {transportReady(data)
              ? t("whatsappTransportReady")
              : t("whatsappTransportBlocked")}
            {data.as_of
              ? ` · ${t("asOf", { as_of: formatAsOf(data.as_of) })}`
              : ""}
          </p>

          {/* Inbound: counts by intent plus the scrubbed previews. */}
          <div data-testid="alan-whatsapp-inbound">
            <h3>{t("whatsappInboundTotal", { count: inboundTotal(data.inbound) })}</h3>
            {inboundEmpty(data.inbound) ? (
              <p className="muted">{t("whatsappInboundEmpty")}</p>
            ) : (
              <>
                <ul
                  className="alan-legend"
                  aria-label={t("whatsappInboundAria")}
                >
                  {inboundIntents(data.inbound).map((row) => (
                    <li key={row.intent} data-testid="alan-whatsapp-intent">
                      {t("whatsappInboundIntent", {
                        intent: row.intent,
                        count: row.count,
                      })}
                    </li>
                  ))}
                </ul>
                <ul className="alan-inbox-list">
                  {inboundLatest(data.inbound).map((item) => (
                    <li
                      key={item.external_id}
                      className="alan-inbox-item"
                      data-testid="alan-whatsapp-inbound-item"
                    >
                      <span className="alan-inbox-summary">{item.summary}</span>
                      <span className="alan-case-meta">
                        {item.intent}
                        {item.received_at
                          ? ` · ${formatAsOf(item.received_at)}`
                          : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>

          {/* Draft: the pending approval, with its template and no name. */}
          <div
            data-testid="alan-whatsapp-draft"
            className="alan-whatsapp-draft"
          >
            <h3>{t("whatsappDraftTitle")}</h3>
            {draftPending(data.draft) ? (
              <>
                <p>
                  <strong>{t("whatsappNothingSent")}</strong>
                </p>
                <p className="muted">
                  {t("whatsappPendingDraft", {
                    count: data.draft?.count ?? 0,
                  })}
                </p>
                {draftTemplate(data.draft) ? (
                  <p className="alan-case-meta">
                    {t("whatsappDraftTemplate", {
                      name: draftTemplate(data.draft),
                    })}
                  </p>
                ) : null}
                {draftApprovalId(data.draft) ? (
                  <p className="alan-case-meta">
                    {draftApprovalId(data.draft)}
                  </p>
                ) : null}
                <Link className="btn btn-ghost" to="/approvals">
                  {t("whatsappOpenApprovals")}
                </Link>
              </>
            ) : (
              <p className="muted">{t("whatsappNothingPending")}</p>
            )}
          </div>

          {/* Receipts: SENT / DELIVERED / READ / FAILED, with an as-of. */}
          <div data-testid="alan-whatsapp-receipts">
            <h3>{t("whatsappReceiptsTitle")}</h3>
            {receiptEmpty(data.receipts) ? (
              <p className="muted">{t("whatsappReceiptEmpty")}</p>
            ) : (
              <>
                <ul className="alan-legend">
                  {receiptRows(data.receipts).map((row) => (
                    <li key={row.status}>
                      <StatusBadge tone={receiptTone(row.status)}>
                        {receiptText(row.status, row.count, locale)}
                      </StatusBadge>
                    </li>
                  ))}
                </ul>
                <p className="muted">
                  {receiptFresh(data.receipts)
                    ? t("whatsappReceiptAsOf", {
                        as_of: formatAsOf(receiptAsOf(data.receipts)),
                      })
                    : t("whatsappReceiptNoAsOf")}
                </p>
              </>
            )}
          </div>

          <p className="muted">{t("whatsappReadOnly")}</p>
          <p className="muted">{t("whatsappOfficialOnly")}</p>
        </>
      )}
    </article>
  );
}
