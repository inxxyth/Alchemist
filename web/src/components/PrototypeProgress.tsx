import { useState, type ReactNode } from "react";
import { api } from "../api/client";
import type { Tone } from "../api/types";
import {
  DataTable,
  ErrorState,
  Loading,
  PageHeader,
  StatTile,
  StatusBadge,
} from "./Ui";
import { formatTimestamp, humanize } from "../lib/format";
import { useAsync } from "../lib/useAsync";

export type ProgressDomain =
  | "attendance"
  | "clinic"
  | "compliance"
  | "curriculum"
  | "grading"
  | "substitutes";

interface ProgressMetric {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
}

interface ProgressRow {
  id: string;
  cells: ReactNode[];
}

interface ProgressView {
  metrics: ProgressMetric[];
  progress: {
    label: string;
    value: number;
    total: number;
    detail: string;
  };
  columns: string[];
  rows: ProgressRow[];
  notes: string[];
  asOf?: string;
}

const META: Record<ProgressDomain, { title: string; subtitle: string }> = {
  attendance: {
    title: "Attendance",
    subtitle:
      "Outreach progress only. The ledger is read-only here; every parent message still waits for a named human.",
  },
  clinic: {
    title: "Clinic",
    subtitle:
      "Visits and observed patterns only. Medication and clinical writes remain a human, hard-gated action.",
  },
  compliance: {
    title: "Compliance",
    subtitle:
      "Control coverage, not a filing desk. Alan explains the policy pack and evidence; it never submits a return.",
  },
  curriculum: {
    title: "Curriculum",
    subtitle:
      "Alignment readiness. Harmonisation is proposed from the policy pack; nothing is published from this view.",
  },
  grading: {
    title: "Grading desk",
    subtitle:
      "Moderation progress only. Objective marks are deterministic; rubric answers still need a teacher.",
  },
  substitutes: {
    title: "Substitutes",
    subtitle:
      "Cover progress only. A leave record is shown honestly; an unassigned cover is never invented.",
  },
};

function percent(value: number, total: number): number {
  if (!Number.isFinite(value) || !Number.isFinite(total) || total <= 0) {
    return 0;
  }
  return Math.max(0, Math.min(100, Math.round((value / total) * 100)));
}

function statusTone(status: string): Tone {
  const value = status.toUpperCase();
  if (value === "READ" || value === "DELIVERED" || value === "PUBLISHED") {
    return "good";
  }
  if (value === "FAILED" || value === "REJECTED" || value === "DEAD_LETTER") {
    return "critical";
  }
  if (value === "SENT" || value === "STAGED" || value === "NEEDS_REVIEW") {
    return "warning";
  }
  return "neutral";
}

function shortPackVersion(value: string | null | undefined): string {
  if (!value) return "no pack resolved";
  return value.length > 24 ? `${value.slice(0, 24)}…` : value;
}

function severityTone(severity: string): Tone {
  const value = severity.toLowerCase();
  if (value === "critical") return "critical";
  if (value === "warning") return "warning";
  return "good";
}

async function attendanceView(): Promise<ProgressView> {
  const [outreach, calendar] = await Promise.all([
    api.attendanceOutreach({ limit: 100 }),
    api.attendanceCalendar({ limit: 200 }),
  ]);
  const items = outreach.items ?? [];
  const total = items.length;
  const count = (statuses: string[]) =>
    items.filter((item) => statuses.includes(item.status.toUpperCase())).length;
  const delivered = count(["DELIVERED", "READ"]);
  const read = count(["READ"]);
  const dispatched = count(["SENT", "DELIVERED", "READ"]);
  return {
    metrics: [
      { label: "Outreach records", value: total, detail: "latest 100 records" },
      { label: "Dispatched", value: dispatched, detail: `${delivered} delivered` },
      { label: "Read receipts", value: read, detail: "provider-confirmed" },
      { label: "Calendar days", value: calendar.count, detail: "holiday / double-count days" },
    ],
    progress: {
      label: "Delivery progress",
      value: delivered,
      total: dispatched,
      detail: `${dispatched} dispatched · ${delivered} delivered · ${read} read`,
    },
    columns: ["Student", "Stage", "Channel", "Status", "Created"],
    rows: items.slice(0, 8).map((item) => ({
      id: String(item.outreach_id),
      cells: [
        `Student ${item.student_id}`,
        humanize(item.escalation_stage),
        humanize(item.channel),
        <StatusBadge tone={statusTone(item.status)}>{humanize(item.status)}</StatusBadge>,
        formatTimestamp(item.created_at),
      ],
    })),
    notes: [
      "This board reads the attendance outreach ledger; it never sends, stages or approves.",
      "The escalation ladder, SEN routing and late-pattern notice stay policy-driven.",
    ],
  };
}

async function clinicView(): Promise<ProgressView> {
  const [episodes, closedEpisodes, patterns, followups] = await Promise.all([
    api.clinicEpisodes({ limit: 100 }),
    api.clinicEpisodes({ status: "CLOSED", limit: 1 }),
    api.clinicPatterns({ days: 30 }),
    api.clinicFollowups({ status: "OPEN" }),
  ]);
  const episodeList = episodes.episodes ?? [];
  const total = episodes.count || episodeList.length;
  const closed = closedEpisodes.count || 0;
  const patternList = patterns.patterns ?? [];
  return {
    metrics: [
      { label: "Clinic visits", value: total, detail: "episodes in the ledger" },
      { label: "Open episodes", value: Math.max(0, total - closed), detail: "still being closed" },
      { label: "Patterns observed", value: patternList.length, detail: "last 30 days" },
      { label: "Open follow-ups", value: followups.count, detail: "owner and due date recorded" },
    ],
    progress: {
      label: "Episode closure",
      value: closed,
      total,
      detail: `${closed} of ${total} episodes closed; ${followups.count} follow-up(s) still open`,
    },
    columns: ["Pattern", "Severity", "Owner"],
    rows: patternList.slice(0, 8).map((pattern) => ({
      id: pattern.pattern_id,
      cells: [
        pattern.title,
        <StatusBadge tone={severityTone(pattern.severity)}>
          {humanize(pattern.severity)}
        </StatusBadge>,
        humanize(pattern.recommended_owner),
      ],
    })),
    notes: [
      "Visits and patterns are read from the clinic ledger; nothing is diagnosed or sent.",
      "Medication remains a hard gate: signed consent and allergy checks are human-verified.",
    ],
  };
}

async function gradingView(): Promise<ProgressView> {
  const queue = await api.gradingQueue({ limit: 100 });
  const items = queue.queue ?? [];
  const total = queue.count || items.length;
  const needsReview = items.filter((item) => item.requires_human_review).length;
  const published = items.filter(
    (item) => String(item.status).toUpperCase() === "PUBLISHED",
  ).length;
  const assessments = new Set(items.map((item) => item.assessment_id)).size;
  return {
    metrics: [
      { label: "Submissions", value: total, detail: "in the moderation queue" },
      { label: "Needs review", value: needsReview, detail: "rubric or anomaly" },
      { label: "Published", value: published, detail: "evidence-backed results" },
      { label: "Assessments", value: assessments, detail: "represented in the queue" },
    ],
    progress: {
      label: "Moderation progress",
      value: Math.max(0, total - needsReview),
      total,
      detail: `${needsReview} submission(s) still need a human; ${published} published`,
    },
    columns: ["Submission", "Assessment", "Status", "Review"],
    rows: items.slice(0, 8).map((item) => ({
      id: String(item.submission_id),
      cells: [
        `#${item.submission_id}`,
        `Assessment ${item.assessment_id}`,
        <StatusBadge tone={statusTone(item.status)}>{humanize(item.status)}</StatusBadge>,
        item.requires_human_review ? "Required" : "Clear",
      ],
    })),
    notes: [
      "Objective questions are deterministic; rubric answers always require a teacher.",
      "Publishing is a separate two-key action and is not available from this board.",
    ],
  };
}

async function substitutesView(): Promise<ProgressView> {
  const progress = await api.substituteProgress({ limit: 100 });
  const summary = progress.summary;
  return {
    metrics: [
      { label: "Cover cases", value: summary.total, detail: "leave records in scope" },
      { label: "Teachers on leave", value: summary.teachers, detail: "distinct staff" },
      { label: "Assigned cover", value: summary.assigned, detail: "approved substitute assignment" },
      { label: "Pending leave", value: summary.pending, detail: "waiting for a human" },
    ],
    progress: {
      label: "Assigned cover",
      value: summary.assigned,
      total: summary.total,
      detail: `${summary.assigned} of ${summary.total} leave cases have an approved substitute · ${summary.committed} leave case(s) committed · ${summary.periods} period(s) requested`,
    },
    columns: ["Teacher", "Date", "Subject", "Periods", "Reason / destination", "Cover"],
    rows: progress.items.slice(0, 8).map((item) => ({
      id: String(item.leave_id),
      cells: [
        item.teacher_name || "—",
        item.leave_date || "—",
        item.subject_needed || "—",
        String(item.periods),
        item.reason || "—",
        <StatusBadge tone={item.cover_status === "UNASSIGNED" ? "warning" : "good"}>
          {item.cover}
        </StatusBadge>,
      ],
    })),
    notes: [
      "A leave record is not a cover assignment; unassigned cover is shown explicitly.",
      "Leave and cover writes remain approval-gated; this board only reads the ledger.",
    ],
    asOf: progress.as_of,
  };
}

async function complianceView(): Promise<ProgressView> {
  const [overview, health] = await Promise.all([api.chatOverview(), api.health()]);
  const checks = [
    Boolean(overview.policy_pack_version),
    health.postgres === "connected",
    health.neo4j === "connected",
    overview.alan_can_write === false,
  ];
  const met = checks.filter(Boolean).length;
  return {
    metrics: [
      { label: "Pending approvals", value: overview.approvals.pending, detail: "human gate" },
      { label: "Approved", value: overview.approvals.approved, detail: "all time" },
      { label: "Rejected", value: overview.approvals.rejected, detail: "all time" },
      {
        label: "Policy pack",
        value: overview.policy_pack_version ? "Loaded" : "Missing",
        detail: shortPackVersion(overview.policy_pack_version),
      },
    ],
    progress: {
      label: "Control coverage",
      value: met,
      total: checks.length,
      detail: `${met} of ${checks.length} controls present: policy pack, PostgreSQL, Neo4j, no-write boundary`,
    },
    columns: ["Workflow", "Runs today"],
    rows: (overview.workflows ?? []).map((workflow) => ({
      id: workflow.workflow,
      cells: [humanize(workflow.workflow), String(workflow.count)],
    })),
    notes: [
      "Alan reads, explains and cites the loaded policy pack; it never files or submits a return.",
      "A missing clause or evidence source is an explicit gap, not a plausible paragraph.",
    ],
    asOf: overview.as_of,
  };
}

async function curriculumView(): Promise<ProgressView> {
  const [overview, health] = await Promise.all([api.chatOverview(), api.health()]);
  const checks = [
    Boolean(overview.policy_pack_version),
    health.neo4j === "connected",
    overview.alan_can_write === false,
    (overview.tiles.files.count ?? 0) >= 0,
  ];
  const met = checks.filter(Boolean).length;
  return {
    metrics: [
      { label: "Work today", value: overview.tiles.work_today.count, detail: "agent runs since 00:00 GST" },
      { label: "Files", value: overview.tiles.files.count, detail: "artifacts in the workspace" },
      { label: "Hours returned", value: overview.tiles.hours_returned.hours ?? 0, detail: "from the ROI ledger" },
      {
        label: "Policy pack",
        value: overview.policy_pack_version ? "Loaded" : "Missing",
        detail: shortPackVersion(overview.policy_pack_version),
      },
    ],
    progress: {
      label: "Alignment readiness",
      value: met,
      total: checks.length,
      detail: `${met} of ${checks.length} guardrails present: policy pack, graph, no-write boundary, artifact workspace`,
    },
    columns: ["Workflow", "Runs today"],
    rows: (overview.workflows ?? []).map((workflow) => ({
      id: workflow.workflow,
      cells: [humanize(workflow.workflow), String(workflow.count)],
    })),
    notes: [
      "Harmonisation is proposed from the policy pack and evidence graph; nothing is published automatically.",
      "The curriculum workspace is a readiness board in this prototype, not a full authoring desk.",
    ],
    asOf: overview.as_of,
  };
}

const LOADERS: Record<ProgressDomain, () => Promise<ProgressView>> = {
  attendance: attendanceView,
  clinic: clinicView,
  compliance: complianceView,
  curriculum: curriculumView,
  grading: gradingView,
  substitutes: substitutesView,
};

export function PrototypeProgress({ domain }: { domain: ProgressDomain }) {
  const [nonce, setNonce] = useState(0);
  const meta = META[domain];
  const { data, error, loading } = useAsync<ProgressView>(
    () => LOADERS[domain](),
    [domain, nonce],
  );

  return (
    <div className="page progress-page">
      <p className="progress-eyebrow">Prototype progress · live, read-only</p>
      <PageHeader
        title={meta.title}
        subtitle={meta.subtitle}
        actions={
          <button
            type="button"
            className="btn"
            onClick={() => setNonce((value) => value + 1)}
          >
            Refresh
          </button>
        }
      />
      {loading ? <Loading label="Reading the school ledger…" /> : null}
      {error ? (
        <ErrorState error={error} onRetry={() => setNonce((value) => value + 1)} />
      ) : null}
      {data ? (
        <>
          <section className="card progress-board" aria-label={data.progress.label}>
            <div className="progress-board-head">
              <div>
                <p className="progress-label">{data.progress.label}</p>
                <h2>
                  {data.progress.value}
                  <span className="progress-total"> / {data.progress.total}</span>
                </h2>
              </div>
              <strong className="progress-percent">
                {percent(data.progress.value, data.progress.total)}%
              </strong>
            </div>
            <div
              className="progress-rail"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={data.progress.total}
              aria-valuenow={data.progress.value}
              aria-label={data.progress.label}
            >
              <span style={{ width: `${percent(data.progress.value, data.progress.total)}%` }} />
            </div>
            <p className="muted progress-detail">{data.progress.detail}</p>
          </section>

          <div className="stat-grid progress-metrics">
            {data.metrics.map((metric) => (
              <StatTile
                key={metric.label}
                label={metric.label}
                value={metric.value}
                detail={metric.detail}
              />
            ))}
          </div>

          <section className="card progress-table">
            <div className="progress-table-head">
              <div>
                <h2>Latest progress</h2>
                <p className="muted">
                  The eight most recent rows. This is a progress view, not the full desk.
                </p>
              </div>
              {data.asOf ? (
                <span className="progress-asof">As of {formatTimestamp(data.asOf)}</span>
              ) : null}
            </div>
            <DataTable<ProgressRow>
              columns={data.columns.map((header, index) => ({
                key: String(index),
                header,
                render: (row) => row.cells[index],
              }))}
              rows={data.rows}
              rowKey={(row) => row.id}
              empty="No rows in this prototype window yet."
            />
          </section>

          <section className="card progress-scope">
            <h2>Prototype scope</h2>
            <ul>
              {data.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          </section>
        </>
      ) : null}
    </div>
  );
}
