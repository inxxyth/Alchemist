// Overview — "what needs me, what happened today, and where is the detail?"
//
// Cognitive-load budget (owner, 2026-12-13): one story at a glance. The
// tiles, the waiting-for-you card and the morning brief are the whole page
// until a person asks for more; everything else lives in a folded group.
// No identifiers, payloads or technical sources are rendered here — those
// belong to the specialised pages (Approvals inbox, Connectors).
//
// Every number still comes from `GET /api/v1/chat/overview`, computed from
// rows. Zero is rendered as zero: no placeholder and no invented count.

import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { formatAsOf, type ChatOverview } from "../../lib/chat";
import {
  BRIEF_TIME_LABEL,
  briefEmptyText,
  briefIsNotYet,
  briefIsRefused,
  briefIsStale,
  briefLines,
  briefRefusalText,
  briefUnavailable,
  briefUnavailableText,
} from "../../lib/brief";
import type { MessageKey } from "../../lib/branding";
import { humanize } from "../../lib/format";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import {
  ErrorState,
  Loading,
  Section,
  StatTile,
} from "../Ui";
import { Sparkline } from "./Infographic";
import { ConnectorHealthCard, InboxCard } from "./ConnectorCards";
import { WhatsAppCard } from "./WhatsAppCard";
import {
  TeamsBriefCard,
  TeamsNotesCard,
  TeamsStagedCard,
} from "./TeamsCards";
import { DataHealthCard, WelfareCard } from "./WelfareCards";
import { AttendanceOutreachCard, FamilyShieldCard } from "./OutreachCards";
import { GradingModerationCard, PortalCosignCard } from "./ModerationCards";
import { ProactiveCard } from "./ProactiveCard";

const TILE_LABELS: MessageKey[] = [
  "tileNeedsYou",
  "tileWorkToday",
  "tileHoursReturned",
];

const TILE_DETAILS: MessageKey[] = [
  "tileNeedsYouDetail",
  "tileWorkTodayDetail",
  "tileHoursReturnedDetail",
];

function tileValues(data: ChatOverview, locale: string): string[] {
  const count = new Intl.NumberFormat(locale);
  return [
    count.format(data.tiles.needs_you.count ?? 0),
    count.format(data.tiles.work_today.count ?? 0),
    (data.tiles.hours_returned.hours ?? 0).toFixed(1),
  ];
}

export function Overview() {
  const { dir, locale, t } = useLocale();
  const [nonce, setNonce] = useState(0);
  const state = useAsync(() => api.chatOverview(), [nonce]);

  if (state.loading) return <Loading label={t("loadingOverview")} />;
  if (state.error) {
    return (
      <ErrorState
        error={state.error}
        onRetry={() => setNonce((value) => value + 1)}
      />
    );
  }
  const data = state.data;
  if (!data) {
    return (
      <section className="alan-overview" data-testid="alan-overview">
        <p className="muted">{t("noOverviewData")}</p>
      </section>
    );
  }

  const values = tileValues(data, locale);
  const week = data.week.map((day) => day.count);
  const workflows = data.workflows.map((row) => row.count);
  const pending = data.tiles.needs_you.count ?? 0;
  const brief = data.brief;
  const briefLineItems = briefLines(brief);
  const briefMissing = briefUnavailable(brief);
  const briefRefused = briefIsRefused(brief);
  const briefStale = !briefIsNotYet(brief) && briefIsStale(brief, Date.now());
  const rtl = dir === "rtl";

  return (
    <section
      className="alan-overview"
      data-testid="alan-overview"
      aria-label={t("overviewAria")}
    >
      <div className="alan-overview-head">
        <p className="alan-greeting">{t("greeting")}</p>
        <p className="muted">
          {t("opsUpdated", { as_of: formatAsOf(data.as_of) })}
        </p>
      </div>

      <div className="stat-grid">
        {TILE_LABELS.map((labelKey, index) => (
          <StatTile
            key={labelKey}
            label={t(labelKey)}
            value={values[index]}
            detail={t(TILE_DETAILS[index])}
          />
        ))}
      </div>

      <article className="card alan-card alan-waiting">
        <h2>{t("waitingForYou")}</h2>
        <p>
          <strong>
            {pending === 0
              ? t("opsAllClear")
              : t("waitingForYouDetail", { count: pending })}
          </strong>
        </p>
        {pending > 0 ? (
          <Link className="btn btn-primary" to="/approvals">
            {t("openApprovals")}
          </Link>
        ) : null}
      </article>

        <article
          className="card alan-card alan-brief"
          data-testid="alan-brief"
          aria-labelledby="alan-brief-title"
        >
          <div className="alan-brief-head">
            <h2 id="alan-brief-title">
              {t("morningBrief", { time: BRIEF_TIME_LABEL })}
            </h2>
            {briefStale ? (
              <span className="badge badge-warning">{t("stale")}</span>
            ) : null}
          </div>

          {briefRefused ? (
            <p>{briefRefusalText(brief, locale)}</p>
          ) : briefLineItems.length === 0 ? (
            <p>{briefEmptyText(brief, locale)}</p>
          ) : (
            <ul className="alan-brief-lines" aria-label={t("countedLines")}>
              {briefLineItems.map((line) => (
                <li
                  key={line.key}
                  className="alan-brief-line"
                  data-testid="alan-brief-line"
                >
                  <span className="alan-brief-line-label">{line.label}</span>
                  <span className="alan-brief-line-value">
                    {line.count} {line.unit}
                  </span>
                </li>
              ))}
            </ul>
          )}

          {briefMissing.map((item) => (
            <p className="muted" key={item.key}>
              {briefUnavailableText(item, locale)}
            </p>
          ))}

          <p className="muted">{t("alanGuardrail")}</p>
        </article>

      <Section
        title={t("opsWatching")}
        count={pending > 0 ? pending : undefined}
        defaultOpen={false}
        testId="alan-overview-needs-you"
      >
        <div className="alan-signal-grid">
          <ProactiveCard />
          <WelfareCard />
          <FamilyShieldCard />
          <AttendanceOutreachCard />
          <GradingModerationCard />
          <PortalCosignCard />
        </div>
      </Section>

      <Section
        title={t("weekAtAGlance")}
        defaultOpen={false}
        testId="alan-overview-week"
      >
        <Sparkline values={week} label={t("workDone7dAria")} rtl={rtl} />
        <p className="muted">
          {t("runsLastSeven", {
            count: week.reduce((sum, count) => sum + count, 0),
            timezone: data.timezone,
          })}
        </p>
        <h3>{t("workflowsToday")}</h3>
        {workflows.length === 0 ? (
          <p className="muted">{t("noRunsToday")}</p>
        ) : (
          <ul className="alan-workflow-list">
            {data.workflows.slice(0, 4).map((row) => (
              <li key={row.workflow}>
                <span>{humanize(row.workflow)}</span>
                <strong>{row.count}</strong>
              </li>
            ))}
          </ul>
        )}
        <p className="muted">
          {t("approved", { count: data.approvals.approved })} ·{" "}
          {t("rejected", { count: data.approvals.rejected })} ·{" "}
          {t("pending", { count: data.approvals.pending })}
          {data.approvals.total > 0
            ? ` · ${t("decisionsAllTime", { count: data.approvals.total })}`
            : ""}
        </p>
      </Section>

      <Section
        title={t("opsMessages")}
        defaultOpen={false}
        testId="alan-overview-channels"
      >
        <div className="alan-signal-grid">
          <InboxCard />
          <WhatsAppCard />
          <TeamsStagedCard />
          <TeamsBriefCard />
          <TeamsNotesCard />
        </div>
      </Section>

      <Section
        title={t("opsConnections")}
        defaultOpen={false}
        testId="alan-overview-connections"
      >
        <div className="alan-signal-grid">
          <DataHealthCard />
          <ConnectorHealthCard rows={data.connectors} />
        </div>
      </Section>
    </section>
  );
}
