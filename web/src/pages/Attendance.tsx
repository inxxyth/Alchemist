import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type {
  AttendanceCalendarResponse,
  AttendanceIssue,
  AttendanceOutreachResponse,
  AttendanceScanResponse,
  AttendanceStageBody,
  AttendanceStageResponse,
} from "../api/types";
import { useAsync } from "../lib/useAsync";
import {
  DataTable,
  EmptyState,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  Section,
  StatTile,
  StatusBadge,
  Token,
} from "../components/Ui";
import type { Tone } from "../api/types";

const STAGES = [
  "DAY_1_NOTICE",
  "DAY_3_FIRST_WARNING",
  "DAY_6_SECOND_WARNING_COUNSELOR",
  "DAY_10_FINAL_WARNING_GUARDIAN_PLEDGE",
  "DAY_15_REGULATOR_REFERRAL_ESIS",
  "STAGE_SEN_SUPPORT_REVIEW",
];

function statusTone(status: string): Tone {
  switch (status) {
    case "ELIGIBLE":
    case "STAGED":
    case "SENT":
    case "DELIVERED":
    case "READ":
      return "good";
    case "DUPLICATE":
    case "COOLDOWN":
      return "warning";
    case "STAGE_REGRESSION":
    case "RECIPIENT_MISSING":
    case "REFUSED":
      return "serious";
    case "ERROR":
    case "FAILED":
      return "critical";
    default:
      return "neutral";
  }
}

function stageLabel(stage: string): string {
  return stage
    .replace(/^DAY_/, "Day ")
    .replace(/_/g, " ")
    .replace(/\bNOTICE\b/, "notice")
    .toLowerCase();
}

export function Attendance() {
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [grade, setGrade] = useState("");
  const [channel, setChannel] = useState<"email" | "whatsapp">("email");
  const [language, setLanguage] = useState("");
  const [minStage, setMinStage] = useState("DAY_1_NOTICE");
  const [includeLateness, setIncludeLateness] = useState(true);
  const [lateThreshold, setLateThreshold] = useState(3);
  const [consolidateFamily, setConsolidateFamily] = useState(false);
  const [scan, setScan] = useState<AttendanceScanResponse | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [preview, setPreview] = useState<AttendanceStageResponse | null>(null);
  const [result, setResult] = useState<AttendanceStageResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [staging, setStaging] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [ledgerNonce, setLedgerNonce] = useState(0);
  const [calendarNonce, setCalendarNonce] = useState(0);
  const [calendarDate, setCalendarDate] = useState("");
  const [calendarLabel, setCalendarLabel] = useState("");
  const [calendarKind, setCalendarKind] = useState("PUBLIC_HOLIDAY");
  const ledger = useAsync<AttendanceOutreachResponse>(
    () => api.attendanceOutreach({ limit: 20 }),
    [ledgerNonce],
  );
  const calendar = useAsync<AttendanceCalendarResponse>(
    () => api.attendanceCalendar({ limit: 200 }),
    [calendarNonce],
  );

  const eligible = (scan?.issues ?? []).filter(
    (issue) => issue.outreach_status === "ELIGIBLE",
  );
  const selectedIssues = (scan?.issues ?? []).filter((issue) =>
    selected.has(issue.student_id),
  );

  function filters(): Omit<AttendanceStageBody, "student_ids" | "dry_run"> {
    const body: Omit<AttendanceStageBody, "student_ids" | "dry_run"> = {
      channel,
      min_stage: minStage,
      include_sen_support: true,
      include_lateness: includeLateness,
      late_threshold: lateThreshold,
      consolidate_family: consolidateFamily,
    };
    if (since) body.since = since;
    if (until) body.until = until;
    if (grade) body.grade_level = Number(grade);
    if (language) body.language = language;
    return body;
  }

  async function runScan(event?: React.FormEvent) {
    event?.preventDefault();
    setLoading(true);
    setError(null);
    setPreview(null);
    setResult(null);
    setSelected(new Set());
    try {
      const body: {
        since?: string;
        until?: string;
        grade_level?: number;
        min_stage: string;
        channel: string;
        language?: string;
        include_sen_support: boolean;
        include_lateness: boolean;
        late_threshold: number;
        consolidate_family: boolean;
      } = {
        channel,
        min_stage: minStage,
        include_sen_support: true,
        include_lateness: includeLateness,
        late_threshold: lateThreshold,
        consolidate_family: consolidateFamily,
      };
      if (since) body.since = since;
      if (until) body.until = until;
      if (grade) body.grade_level = Number(grade);
      if (language) body.language = language;
      setScan(await api.attendanceIssues(body));
    } catch (problem) {
      setError(problem);
      setScan(null);
    } finally {
      setLoading(false);
    }
  }

  function toggle(studentId: number) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(studentId)) next.delete(studentId);
      else next.add(studentId);
      return next;
    });
  }

  function selectAllEligible() {
    setSelected(new Set(eligible.map((issue) => issue.student_id)));
  }

  async function stage(dryRun: boolean) {
    const ids = selectedIssues.length
      ? selectedIssues.map((issue) => issue.student_id)
      : eligible.map((issue) => issue.student_id);
    if (!ids.length) {
      setError(new Error("No eligible student is selected."));
      return;
    }
    setStaging(true);
    setError(null);
    try {
      const response = await api.stageAttendance({
        ...filters(),
        student_ids: ids,
        dry_run: dryRun,
      });
      if (dryRun) {
        setPreview(response);
      } else {
        setResult(response);
        setPreview(null);
        setSelected(new Set());
      }
    } catch (problem) {
      setError(problem);
    } finally {
      setStaging(false);
    }
  }

  async function addCalendarDate(event: React.FormEvent) {
    event.preventDefault();
    if (!calendarDate) return;
    setError(null);
    try {
      await api.attendanceCalendarUpdate({
        action: "ADD",
        dates: [calendarDate],
        kind: calendarKind,
        label: calendarLabel || undefined,
      });
      setCalendarDate("");
      setCalendarLabel("");
      setCalendarNonce((value) => value + 1);
    } catch (problem) {
      setError(problem);
    }
  }

  async function removeCalendarDate(day: string) {
    setError(null);
    try {
      await api.attendanceCalendarUpdate({
        action: "REMOVE",
        dates: [day],
        kind: calendarKind,
      });
      setCalendarNonce((value) => value + 1);
    } catch (problem) {
      setError(problem);
    }
  }

  const approvalHref = result
    ? `/approvals?outreach_kind=ATTENDANCE_ESCALATION&batch_id=${encodeURIComponent(
        result.batch_id,
      )}`
    : "/approvals?outreach_kind=ATTENDANCE_ESCALATION";

  return (
    <div className="page">
      <PageHeader
        title="Attendance"
        subtitle="Scan unexcused absences, stage WhatsApp or email notices, and approve the batch. Nothing is sent until a human approves it."
      />
      <form className="form-row" onSubmit={(event) => void runScan(event)}>
        <label>
          Since
          <input
            type="date"
            value={since}
            onChange={(event) => setSince(event.target.value)}
          />
        </label>
        <label>
          Until
          <input
            type="date"
            value={until}
            onChange={(event) => setUntil(event.target.value)}
          />
        </label>
        <label>
          Grade
          <input
            type="number"
            min="1"
            max="12"
            value={grade}
            onChange={(event) => setGrade(event.target.value)}
          />
        </label>
        <label>
          Channel
          <select
            value={channel}
            onChange={(event) =>
              setChannel(event.target.value as "email" | "whatsapp")
            }
          >
            <option value="email">Email</option>
            <option value="whatsapp">WhatsApp</option>
          </select>
        </label>
        <label>
          Language
          <select
            value={language}
            onChange={(event) => setLanguage(event.target.value)}
          >
            <option value="">Family preference</option>
            <option value="en">English</option>
            <option value="ar">العربية</option>
          </select>
        </label>
        <label>
          Min stage
          <select
            value={minStage}
            onChange={(event) => setMinStage(event.target.value)}
          >
            {STAGES.map((stage) => (
              <option key={stage} value={stage}>
                {stageLabel(stage)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Late threshold
          <input
            type="number"
            min="1"
            max="20"
            value={lateThreshold}
            onChange={(event) => setLateThreshold(Number(event.target.value))}
          />
        </label>
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={includeLateness}
            onChange={(event) => setIncludeLateness(event.target.checked)}
          />
          Include lateness
        </label>
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={consolidateFamily}
            onChange={(event) => setConsolidateFamily(event.target.checked)}
          />
          Consolidate same-stage siblings
        </label>
        <button type="submit" className="btn btn-primary" disabled={loading}>
          {loading ? "Scanning…" : "Scan attendance"}
        </button>
      </form>

      {error ? <ErrorState error={error} /> : null}
      {loading ? <Loading label="Reading absence evidence and the outreach ledger…" /> : null}

      {scan ? (
        <>
          <section className="stat-grid">
            <StatTile label="Issues found" value={scan.count} />
            <StatTile
              label="Eligible to stage"
              value={eligible.length}
              tone={eligible.length ? "warning" : "good"}
            />
            <StatTile
              label="Already staged or sent"
              value={
                (scan.counts_by_status.DUPLICATE ?? 0) +
                (scan.counts_by_status.COOLDOWN ?? 0)
              }
            />
            <StatTile
              label="No recipient"
              value={scan.counts_by_status.RECIPIENT_MISSING ?? 0}
              tone={
                (scan.counts_by_status.RECIPIENT_MISSING ?? 0) ? "serious" : "good"
              }
            />
          </section>

          <div className="button-row">
            <button type="button" className="btn" onClick={selectAllEligible}>
              Select all eligible
            </button>
            <button type="button" className="btn" onClick={() => setSelected(new Set())}>
              Clear selection
            </button>
            <button
              type="button"
              className="btn"
              disabled={staging || !eligible.length}
              onClick={() => void stage(true)}
            >
              Preview selected
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={staging || !eligible.length}
              onClick={() => void stage(false)}
            >
              {staging ? "Staging…" : "Stage for approval"}
            </button>
            <Link className="btn btn-ghost" to={approvalHref}>
              Open attendance approvals
            </Link>
          </div>

          {selected.size ? (
            <p className="muted">
              {selected.size} selected · {selectedIssues.length} in this scan.
            </p>
          ) : null}

          <DataTable<AttendanceIssue>
            columns={[
              {
                key: "select",
                header: "",
                render: (row) => (
                  <input
                    type="checkbox"
                    aria-label={`Select ${row.student_name}`}
                    checked={selected.has(row.student_id)}
                    disabled={row.outreach_status !== "ELIGIBLE"}
                    onChange={() => toggle(row.student_id)}
                  />
                ),
              },
              { key: "student_name", header: "Student" },
              {
                key: "issue_type",
                header: "Type",
                render: (row) => (
                  <StatusBadge tone={row.issue_type === "LATENESS" ? "warning" : "neutral"}>
                    {row.issue_type === "LATENESS" ? "Lateness" : "Absence"}
                  </StatusBadge>
                ),
              },
              {
                key: "grade_level",
                header: "Grade",
                render: (row) => (row.grade_level ? String(row.grade_level) : "—"),
              },
              {
                key: "effective_days",
                header: "Evidence",
                render: (row) =>
                  row.issue_type === "LATENESS"
                    ? `${row.late_count} late`
                    : `${row.effective_days.toFixed(1)} days`,
              },
              {
                key: "stage",
                header: "Stage",
                render: (row) => <StatusBadge tone="warning">{row.stage_label}</StatusBadge>,
              },
              {
                key: "recipient",
                header: "Recipient",
                render: (row) => row.to ?? "—",
              },
              {
                key: "outreach_status",
                header: "Status",
                render: (row) => (
                  <StatusBadge tone={statusTone(row.outreach_status)}>
                    {row.outreach_status}
                  </StatusBadge>
                ),
              },
              {
                key: "last_absence_date",
                header: "Last absence",
                render: (row) => row.last_absence_date ?? "—",
              },
            ]}
            rows={scan.issues}
            rowKey={(row) => `${row.student_id}:${row.issue_type}:${row.stage}`}
            rowDetail={(row) => (
              <div>
                <p>
                  <strong>{row.stage_label}.</strong> {row.stage_description}
                </p>
                <p className="muted">
                  Absence dates: {row.absence_dates.join(", ") || "—"}
                  {row.double_counted_dates.length
                    ? ` · double-counted: ${row.double_counted_dates.join(", ")}`
                    : ""}
                </p>
                {row.reason_code ? (
                  <p className="muted">
                    Reason: {row.reason_code}
                    {row.cooldown_until ? ` · cooldown until ${row.cooldown_until}` : ""}
                  </p>
                ) : null}
                {row.existing_approval_id ? (
                  <p className="muted">Existing approval: {row.existing_approval_id}</p>
                ) : null}
                <JsonBlock value={row} label="Raw issue evidence" />
              </div>
            )}
            empty="No unexcused absences matched this window."
            caption={`${scan.count} issue(s) · ${scan.window.since} to ${scan.window.until}`}
          />
        </>
      ) : null}

      {preview ? (
        <section className="card">
          <h2>Preview — nothing staged yet</h2>
          <p className="muted">
            {preview.counts.staged ?? 0} eligible · {preview.count} previewed.
            Curfew and recipient checks are shown per row.
          </p>
          {preview.items.length ? (
            <>
              <p>
                <strong>{preview.items[0].student_name}</strong> ·{" "}
                {preview.items[0].subject ?? "WhatsApp message"}
              </p>
              <pre className="message-preview">{preview.items[0].body}</pre>
            </>
          ) : (
            <EmptyState title="No preview available." />
          )}
          <JsonBlock value={preview.items} label="All previewed notices" />
        </section>
      ) : null}

      {result ? (
        <section className="card">
          <h2>
            {result.status === "STAGED"
              ? "Staged for human approval"
              : "Nothing staged"}
          </h2>
          <p>
            Batch <Token label="batch id">{result.batch_id}</Token> ·{" "}
            {result.counts.staged ?? 0} staged ·{" "}
            {result.counts.duplicate ?? 0} duplicate ·{" "}
            {result.counts.refused ?? 0} refused ·{" "}
            {result.counts.skipped ?? 0} skipped.
          </p>
          {result.truncated ? (
            <p className="muted">
              The batch was capped at 200 notices. Rescan and stage the rest in a
              second batch.
            </p>
          ) : null}
          <p className="muted">
            Nothing has been sent. Open the approvals inbox to review the
            rendered message and approve or reject the batch.
          </p>
          <Link className="btn btn-primary" to={approvalHref}>
            Review batch {result.batch_id}
          </Link>
          <JsonBlock value={result.items} label="Staged items" />
        </section>
      ) : null}

      <Section
        title="School calendar"
        summary="Holiday dates drive the Friday/holiday double-count rule"
        defaultOpen={false}
      >
        <section className="card">
        <p className="muted">
          Adding a date changes the effective-day math on the next scan.
        </p>
        <form className="form-row" onSubmit={(event) => void addCalendarDate(event)}>
          <label>
            Date
            <input
              type="date"
              value={calendarDate}
              onChange={(event) => setCalendarDate(event.target.value)}
            />
          </label>
          <label>
            Kind
            <select
              value={calendarKind}
              onChange={(event) => setCalendarKind(event.target.value)}
            >
              <option value="PUBLIC_HOLIDAY">Public holiday</option>
              <option value="SCHOOL_HOLIDAY">School holiday</option>
              <option value="EXAM_DAY">Exam day</option>
            </select>
          </label>
          <label>
            Label
            <input
              value={calendarLabel}
              placeholder="Optional"
              onChange={(event) => setCalendarLabel(event.target.value)}
            />
          </label>
          <button type="submit" className="btn" disabled={!calendarDate}>
            Add date
          </button>
        </form>
        {calendar.loading ? <Loading label="Reading calendar…" /> : null}
        {calendar.error ? (
          <ErrorState error={calendar.error} onRetry={() => setCalendarNonce((v) => v + 1)} />
        ) : null}
        {calendar.data ? (
          <DataTable
            columns={[
              { key: "calendar_date", header: "Date" },
              { key: "kind", header: "Kind" },
              {
                key: "label",
                header: "Label",
                render: (row) => row.label ?? "—",
              },
              {
                key: "remove",
                header: "",
                render: (row) => (
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => void removeCalendarDate(row.calendar_date)}
                  >
                    Remove
                  </button>
                ),
              },
            ]}
            rows={calendar.data.entries}
            rowKey={(row) => String(row.calendar_id)}
            empty="No calendar dates on file; the environment fallback is used."
            caption={`${calendar.data.count} calendar date(s)`}
          />
        ) : null}
        </section>
      </Section>

      <Section
        title="Recent outreach"
        summary="Ledger of staged, sent, delivered and read notices"
        defaultOpen={false}
      >
        <section className="card">
        <div className="button-row">
          <button
            type="button"
            className="btn"
            onClick={() => setLedgerNonce((value) => value + 1)}
          >
            Refresh ledger
          </button>
        </div>
        {ledger.loading ? <Loading label="Reading outreach ledger…" /> : null}
        {ledger.error ? (
          <ErrorState error={ledger.error} onRetry={() => setLedgerNonce((v) => v + 1)} />
        ) : null}
        {ledger.data ? (
          <DataTable
            columns={[
              { key: "batch_id", header: "Batch" },
              { key: "student_id", header: "Student" },
              {
                key: "escalation_stage",
                header: "Stage",
                render: (row) => stageLabel(row.escalation_stage),
              },
              { key: "channel", header: "Channel" },
              {
                key: "status",
                header: "Status",
                render: (row) => (
                  <StatusBadge tone={statusTone(row.status)}>{row.status}</StatusBadge>
                ),
              },
              {
                key: "provider_message_id",
                header: "Provider ID",
                render: (row) => row.provider_message_id ?? "—",
              },
              {
                key: "delivered_at",
                header: "Delivered",
                render: (row) => row.delivered_at ?? "—",
              },
              {
                key: "read_at",
                header: "Read",
                render: (row) => row.read_at ?? "—",
              },
            ]}
            rows={ledger.data.items}
            rowKey={(row) => String(row.outreach_id)}
            empty="No attendance outreach has been staged yet."
            caption={`${ledger.data.count} ledger row(s)`}
          />
        ) : null}
        </section>
      </Section>
    </div>
  );
}
