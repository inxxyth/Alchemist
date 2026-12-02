// Brain v2.1 Phase 5 — the proactive scans card.
//
// Read-only by construction: it calls one GET and renders the counts, the
// refusal reason and the proposed tasks the worker produced. There is no
// approve, execute or send control here.

import { api } from "../../api/client";
import { formatAsOf } from "../../lib/chat";
import {
  PROACTIVE_TIME_LABEL,
  proactiveIsNotYet,
  proactiveIsRefused,
  proactiveLines,
  proactiveScans,
  proactiveSummary,
  proactiveTasks,
  type ProactiveLatest,
  type ProactiveScan,
} from "../../lib/proactive";
import type { MessageKey } from "../../lib/branding";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";

function statusKey(scan: ProactiveScan): MessageKey {
  if (proactiveIsRefused(scan)) return "proactiveScanRefused";
  if (proactiveIsNotYet(scan)) return "proactiveScanNotYet";
  if (scan.stale) return "proactiveStale";
  return "proactiveScanOk";
}

function statusClass(scan: ProactiveScan): string {
  if (proactiveIsRefused(scan)) return "badge-critical";
  if (proactiveIsNotYet(scan) || scan.stale) return "badge-warning";
  return "badge-neutral";
}

function ScanBody({ scan }: { scan: ProactiveScan }) {
  const { t } = useLocale();
  const lines = proactiveLines(scan);
  const tasks = proactiveTasks(scan);
  return (
    <>
      <div className="alan-case-head">
        <span className="alan-case-title">{scan.label}</span>
        <span className={`badge ${statusClass(scan)}`}>
          {t(statusKey(scan))}
        </span>
      </div>
      {scan.local_date ? (
        <span className="alan-case-meta">
          {scan.local_date}
          {scan.as_of ? ` · ${t("asOf", { as_of: formatAsOf(scan.as_of) })}` : ""}
        </span>
      ) : null}
      <span className="alan-case-detail">{proactiveSummary(scan)}</span>

      {proactiveIsRefused(scan) || proactiveIsNotYet(scan) ? null : lines.length > 0 ? (
        <ul className="alan-brief-lines" aria-label={t("countedLines")}>
          {lines.map((line) => (
            <li
              key={line.key}
              className="alan-brief-line"
              data-testid="alan-proactive-line"
            >
              <span className="alan-brief-line-label">{line.label}</span>
              <span className="alan-brief-line-value">
                {line.count} {line.unit}
              </span>
              <span className="alan-brief-line-source">{line.source}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {tasks.length > 0 ? (
        <ul className="alan-case-list" aria-label={t("proactiveTasksAria")}>
          {tasks.map((task, index) => (
            <li
              key={`${scan.workflow}-${index}`}
              className="alan-case"
              data-testid="alan-proactive-task"
            >
              <span className="alan-case-detail">{task.proposal}</span>
              <span className="alan-case-meta">{task.reason}</span>
            </li>
          ))}
        </ul>
      ) : (
        <span className="alan-case-meta">{t("proactiveNoTasks")}</span>
      )}
    </>
  );
}

function ProactiveBody({ latest }: { latest: ProactiveLatest | null }) {
  const { t } = useLocale();
  const scans = proactiveScans(latest);
  if (scans.length === 0) {
    return <p className="muted">{t("proactiveEmpty")}</p>;
  }
  return (
    <>
      <p className="muted">
        {t("proactiveSchedule", { time: PROACTIVE_TIME_LABEL })}
      </p>
      <ul className="alan-case-list" aria-label={t("proactiveScansAria")}>
        {scans.map((scan) => (
          <li
            key={scan.workflow}
            className="alan-case"
            data-testid={`alan-proactive-${scan.workflow}`}
          >
            <ScanBody scan={scan} />
          </li>
        ))}
      </ul>
      <p className="muted">{t("proactiveReadOnly")}</p>
    </>
  );
}

export function ProactiveCard() {
  const { t } = useLocale();
  const state = useAsync(() => api.proactiveLatest(), []);
  return (
    <article
      className="card alan-card alan-proactive"
      data-testid="alan-proactive"
      aria-labelledby="alan-proactive-title"
    >
      <h2 id="alan-proactive-title">{t("proactiveTitle")}</h2>
      {state.loading ? (
        <p className="muted">{t("proactiveLoading")}</p>
      ) : state.error ? (
        <p className="muted">{t("proactiveUnavailable")}</p>
      ) : (
        <ProactiveBody latest={state.data} />
      )}
    </article>
  );
}
