// Overview tab — "what has Alan done, what needs me, what did it save?".
//
// Every number comes from `GET /api/v1/chat/overview`, which computes it from
// rows (`agent_runs`, `approval_actions`, `chat_artifacts`, `roi_events`).
// Zero is rendered as zero: there is no placeholder and no invented count.
// Every panel carries the API's as-of label.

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
import {
  ALAN_GREETING,
  ALAN_GUARDRAIL,
  ALAN_NOTHING_STAGED,
  ALAN_NOTHING_STAGED_DETAIL,
  ALAN_TILES,
} from "../../lib/plugin";
import { useAsync } from "../../lib/useAsync";
import { ErrorState, Loading, StatTile } from "../Ui";
import { BarChart, Donut, Sparkline } from "./Infographic";
import { DataHealthCard, WelfareCard } from "./WelfareCards";
import { AttendanceOutreachCard, FamilyShieldCard } from "./OutreachCards";
import { GradingModerationCard, PortalCosignCard } from "./ModerationCards";

function tileValues(data: ChatOverview): string[] {
  return [
    String(data.tiles.work_today.count ?? 0),
    String(data.tiles.needs_you.count ?? 0),
    String(data.tiles.files.count ?? 0),
    (data.tiles.hours_returned.hours ?? 0).toFixed(1),
  ];
}

function tileDetails(data: ChatOverview): string[] {
  return [
    data.tiles.work_today.detail ?? "agent runs since 00:00 GST",
    data.tiles.needs_you.detail ?? "actions pending human approval",
    data.tiles.files.detail ?? "artifacts in the school workspace",
    data.tiles.hours_returned.detail ?? "from the ROI ledger",
  ];
}

export function Overview() {
  const [nonce, setNonce] = useState(0);
  const state = useAsync(() => api.chatOverview(), [nonce]);

  if (state.loading) return <Loading label="Loading the overview…" />;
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
        <p className="muted">The overview returned no data.</p>
      </section>
    );
  }

  const values = tileValues(data);
  const details = tileDetails(data);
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

  return (
    <section
      className="alan-overview"
      data-testid="alan-overview"
      aria-label="Alan overview"
    >
      <div className="alan-overview-head">
        <p className="alan-greeting">{ALAN_GREETING}</p>
        <p className="muted">
          As of {formatAsOf(data.as_of)} · computed from live rows
          {data.policy_pack_version
            ? ` · pack ${shortHash(data.policy_pack_version)}`
            : ""}
        </p>
      </div>

      <div className="stat-grid">
        {ALAN_TILES.map((tile, index) => (
          <StatTile
            key={tile.label}
            label={tile.label}
            value={values[index]}
            detail={details[index]}
          />
        ))}
      </div>

      <div className="grid-2">
        <article className="card alan-card">
          <h2>Work done (7-day)</h2>
          <Sparkline values={week} label="Agent runs over the last seven days" />
          <p className="muted">
            {week.reduce((sum, count) => sum + count, 0)} run(s) across the last
            seven days, {data.timezone}.
          </p>
        </article>

        <article className="card alan-card">
          <h2>Workflows today</h2>
          <BarChart
            values={workflows}
            labels={workflowLabels}
            label="Agent runs by workflow today"
          />
          <p className="muted">
            {workflows.length === 0
              ? "No agent runs yet today."
              : workflowLabels.join(" · ")}
          </p>
        </article>

        <article className="card alan-card">
          <h2>Approval outcomes</h2>
          <Donut values={approvalSeries} label="Approval outcomes" />
          <ul className="alan-legend">
            <li>
              <span className="alan-dot alan-dot-good" aria-hidden="true" />
              Approved {data.approvals.approved}
            </li>
            <li>
              <span className="alan-dot alan-dot-critical" aria-hidden="true" />
              Rejected {data.approvals.rejected}
            </li>
            <li>
              <span className="alan-dot alan-dot-warning" aria-hidden="true" />
              Pending {data.approvals.pending}
            </li>
          </ul>
          <p className="muted">
            {data.approvals.total === 0
              ? "No approval decisions recorded yet."
              : `${data.approvals.total} decision(s), all time.`}
          </p>
        </article>

        <article
          className="card alan-card alan-brief"
          data-testid="alan-brief"
          aria-labelledby="alan-brief-title"
        >
          <div className="alan-brief-head">
            <h2 id="alan-brief-title">Morning brief · {BRIEF_TIME_LABEL}</h2>
            {briefStale ? (
              <span className="badge badge-warning">Stale</span>
            ) : null}
          </div>

          {briefIsNotYet(brief) ? null : (
            <p className="muted">
              As of {formatAsOf(briefAsOf(brief))}
              {brief.brief_date ? ` · ${brief.brief_date}` : ""}
            </p>
          )}

          {briefRefused ? (
            <p>{briefRefusalText(brief)}</p>
          ) : briefLineItems.length === 0 ? (
            <p>{briefEmptyText(brief)}</p>
          ) : (
            <ul className="alan-brief-lines" aria-label="Counted lines">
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
                    {line.as_of ? ` · as of ${formatAsOf(line.as_of)}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}

          {briefMissing.map((item) => (
            <p className="muted" key={item.key}>
              {briefUnavailableText(item)}
            </p>
          ))}

          <p className="muted">{ALAN_GUARDRAIL}</p>
        </article>

        <WelfareCard />
        <DataHealthCard />
        <FamilyShieldCard />
        <AttendanceOutreachCard />
        <GradingModerationCard />
        <PortalCosignCard />
      </div>

      <article className="card alan-card alan-approvals">
        <h2>Needs you</h2>
        <p>
          <strong>{pending === 0 ? ALAN_NOTHING_STAGED : `${pending} waiting`}</strong>
        </p>
        <p className="muted">
          {pending === 0
            ? ALAN_NOTHING_STAGED_DETAIL
            : "A named human approves or rejects every external action. Alan cannot approve or execute anything."}
        </p>
        <Link className="btn btn-ghost" to="/approvals">
          Open approvals
        </Link>
      </article>
    </section>
  );
}
