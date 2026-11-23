// Overview tab — "what has Alan done, what needs me, what did it save?".
//
// Every number comes from `GET /api/v1/chat/overview`, which computes it from
// rows (`agent_runs`, `approval_actions`, `chat_artifacts`, `roi_events`).
// Zero is rendered as zero: there is no placeholder and no invented count.
// Every panel carries the API's as-of label. Static copy is localized; server
// facts (workflow names, sources, counts) are never translated.

import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { formatAsOf, shortHash, type ChatOverview } from "../../lib/chat";
import {
  BRIEF_TIME_LABEL,
  briefAsOf,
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
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { ErrorState, Loading, StatTile } from "../Ui";
import { BarChart, Donut, Sparkline } from "./Infographic";
import { ConnectorHealthCard, InboxCard } from "./ConnectorCards";
import { HostIntegrationCard } from "./HostIntegrationCard";
import { WhatsAppCard } from "./WhatsAppCard";
import {
  TeamsBriefCard,
  TeamsNotesCard,
  TeamsStagedCard,
} from "./TeamsCards";
import { DataHealthCard, WelfareCard } from "./WelfareCards";
import { AttendanceOutreachCard, FamilyShieldCard } from "./OutreachCards";
import { GradingModerationCard, PortalCosignCard } from "./ModerationCards";

const TILE_LABELS: MessageKey[] = [
  "tileWorkToday",
  "tileNeedsYou",
  "tileFiles",
  "tileHoursReturned",
];

const TILE_DETAILS: MessageKey[] = [
  "tileWorkTodayDetail",
  "tileNeedsYouDetail",
  "tileFilesDetail",
  "tileHoursReturnedDetail",
];

function tileValues(data: ChatOverview): string[] {
  return [
    String(data.tiles.work_today.count ?? 0),
    String(data.tiles.needs_you.count ?? 0),
    String(data.tiles.files.count ?? 0),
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

  const values = tileValues(data);
  const week = data.week.map((day) => day.count);
  const workflows = data.workflows.map((row) => row.count);
  const workflowLabels = data.workflows.map((row) => row.workflow);
  const approvalSeries = [
    data.approvals.approved,
    data.approvals.rejected,
    data.approvals.pending,
  ];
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
          {t("overviewAsOf", { as_of: formatAsOf(data.as_of) })}
          {data.policy_pack_version
            ? ` · ${t("packLabel", { pack: shortHash(data.policy_pack_version) })}`
            : ""}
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

      <div className="grid-2">
        <article className="card alan-card">
          <h2>{t("workDone7d")}</h2>
          <Sparkline
            values={week}
            label={t("workDone7dAria")}
            rtl={rtl}
          />
          <p className="muted">
            {t("runsLastSeven", {
              count: week.reduce((sum, count) => sum + count, 0),
              timezone: data.timezone,
            })}
          </p>
        </article>

        <article className="card alan-card">
          <h2>{t("workflowsToday")}</h2>
          <BarChart
            values={workflows}
            labels={workflowLabels}
            label={t("workflowsTodayAria")}
            rtl={rtl}
          />
          <p className="muted">
            {workflows.length === 0
              ? t("noRunsToday")
              : workflowLabels.join(" · ")}
          </p>
        </article>

        <article className="card alan-card">
          <h2>{t("approvalOutcomes")}</h2>
          <Donut values={approvalSeries} label={t("approvalOutcomesAria")} />
          <ul className="alan-legend">
            <li>
              <span className="alan-dot alan-dot-good" aria-hidden="true" />
              {t("approved", { count: data.approvals.approved })}
            </li>
            <li>
              <span className="alan-dot alan-dot-critical" aria-hidden="true" />
              {t("rejected", { count: data.approvals.rejected })}
            </li>
            <li>
              <span className="alan-dot alan-dot-warning" aria-hidden="true" />
              {t("pending", { count: data.approvals.pending })}
            </li>
          </ul>
          <p className="muted">
            {data.approvals.total === 0
              ? t("noDecisions")
              : t("decisionsAllTime", { count: data.approvals.total })}
          </p>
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

          {briefIsNotYet(brief) ? null : (
            <p className="muted">
              {t("asOfCapital", { as_of: formatAsOf(briefAsOf(brief)) })}
              {brief.brief_date ? ` · ${brief.brief_date}` : ""}
            </p>
          )}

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
                  <span className="alan-brief-line-source">
                    {line.source}
                    {line.as_of
                      ? ` · ${t("asOf", { as_of: formatAsOf(line.as_of) })}`
                      : ""}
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

        <WelfareCard />
        <DataHealthCard />
        <ConnectorHealthCard rows={data.connectors} />
        <HostIntegrationCard />
        <InboxCard />
        <WhatsAppCard />
        <TeamsStagedCard />
        <TeamsBriefCard />
        <TeamsNotesCard />
        <FamilyShieldCard />
        <AttendanceOutreachCard />
        <GradingModerationCard />
        <PortalCosignCard />
      </div>

      <article className="card alan-card alan-approvals">
        <h2>{t("needsYou")}</h2>
        <p>
          <strong>
            {pending === 0
              ? t("nothingStaged")
              : t("waiting", { count: pending })}
          </strong>
        </p>
        <p className="muted">
          {pending === 0
            ? t("nothingStagedDetail")
            : t("approvalsBody")}
        </p>
        <Link className="btn btn-ghost" to="/approvals">
          {t("openApprovals")}
        </Link>
      </article>
    </section>
  );
}
