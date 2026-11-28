import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type {
  ClinicCatalog,
  ClinicEpisode,
  ClinicEvidencePack,
  ClinicFollowup,
  ClinicIncidentReport,
  ClinicIssueConsentResponse,
  ClinicPattern,
  ClinicPatternResponse,
  ClinicStudent,
  ClinicStudentSummaryResponse,
} from "../api/types";
import { useAuth } from "../auth/AuthContext";
import {
  DataTable,
  EmptyState,
  ErrorState,
  JsonBlock,
  Loading,
  PageHeader,
  StatTile,
  StatusBadge,
  Token,
} from "../components/Ui";
import {
  clinicApprovalHref,
  clinicErrorCode,
  clinicErrorMessage,
  completenessLabel,
  episodeStatusTone,
  formatClinicTime,
  patternTone,
} from "../lib/clinic";
import { humanize, truncate } from "../lib/format";
import { useAsync } from "../lib/useAsync";

const todayPlus = (days: number) =>
  new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);

const FOLLOWUP_REASON: Record<string, { source: string; reason_code: string }> = {
  repeat_visit: { source: "repeat_visit", reason_code: "REPEAT_VISIT_REVIEW" },
  possible_outbreak: { source: "outbreak", reason_code: "OUTBREAK_REVIEW" },
  safeguarding_review: { source: "safeguarding", reason_code: "SAFEGUARDING_REVIEW" },
  incomplete_episode: { source: "incomplete_episode", reason_code: "INCOMPLETE_EPISODE" },
  medication_safety: { source: "medication", reason_code: "MEDICATION_REVIEW" },
  absence_correlation: { source: "absence_correlation", reason_code: "ABSENCE_CORRELATION" },
  overdue_followup: { source: "manual", reason_code: "CLINIC_FOLLOW_UP" },
};

function PatientCard({
  student,
  summary,
  catalog,
  onOpen,
  busy,
}: {
  student: ClinicStudent | null;
  summary: ClinicStudentSummaryResponse | null;
  catalog: ClinicCatalog | null;
  onOpen: (body: Record<string, unknown>) => void;
  busy: boolean;
}) {
  const [complaint, setComplaint] = useState("headache");
  const [triage, setTriage] = useState("routine");
  const [arrival, setArrival] = useState("walk_in");
  const [temperature, setTemperature] = useState("");
  const [detail, setDetail] = useState("");

  if (!student || !summary) {
    return (
      <section className="card">
        <h2>Patient</h2>
        <EmptyState title="Select a student" detail="Search above to open the clinic record." />
      </section>
    );
  }

  const profile = summary.profile;
  return (
    <section className="card" data-testid="clinic-patient">
      <h2>
        {student.first_name} {student.last_name} · Grade {student.grade_level}
      </h2>
      <p className="muted">
        Student {student.student_id}
        {student.source_student_id ? ` · SIS ${student.source_student_id}` : ""}
        {` · ${summary.recent_visit_count_30d} visit(s) in 30 days`}
      </p>
      <div className="stat-row">
        <StatTile label="Vaccination" value={String(summary.vaccination.status ?? "—")} />
        <StatTile label="Valid consents" value={summary.consents.filter((c) => c.valid).length} />
        <StatTile label="Open follow-ups" value={summary.open_followups.length} />
      </div>
      <h3>Medical profile</h3>
      <p>
        <strong>Allergies:</strong>{" "}
        {profile.allergies.length
          ? profile.allergies.map((a) => String(a.label ?? a.code ?? "allergy")).join(", ")
          : "None recorded"}
      </p>
      <p>
        <strong>Chronic conditions:</strong>{" "}
        {profile.chronic_conditions.length
          ? profile.chronic_conditions.map((c) => String(c.label ?? c.code ?? "condition")).join(", ")
          : "None recorded"}
      </p>
      <h3>Open a clinic episode</h3>
      <div className="form-row">
        <label>
          Arrival
          <select value={arrival} onChange={(event) => setArrival(event.target.value)}>
            {(catalog?.arrival_sources ?? ["walk_in"]).map((value) => (
              <option key={value} value={value}>{humanize(value)}</option>
            ))}
          </select>
        </label>
        <label>
          Complaint
          <select value={complaint} onChange={(event) => setComplaint(event.target.value)}>
            {(catalog?.complaints ?? []).map((item) => (
              <option key={item.code} value={item.code}>{item.label}</option>
            ))}
          </select>
        </label>
        <label>
          Triage
          <select value={triage} onChange={(event) => setTriage(event.target.value)}>
            {(catalog?.triage_levels ?? ["routine"]).map((value) => (
              <option key={value} value={value}>{humanize(value)}</option>
            ))}
          </select>
        </label>
        <label>
          Temperature °C
          <input value={temperature} onChange={(event) => setTemperature(event.target.value)} inputMode="decimal" />
        </label>
        <label>
          Notes
          <input value={detail} onChange={(event) => setDetail(event.target.value)} />
        </label>
        <button
          type="button"
          className="btn btn-primary"
          data-testid="clinic-open"
          disabled={busy}
          onClick={() =>
            onOpen({
              student_id: student.student_id,
              arrival_source: arrival,
              presenting_complaint: complaint,
              triage_level: triage,
              temperature_c: temperature ? Number(temperature) : null,
              complaint_detail: detail || null,
              observations: {},
            })
          }
        >
          Open episode
        </button>
      </div>
    </section>
  );
}

function ConsentCard({
  student,
  catalog,
  issued,
  onIssue,
  onSign,
  busy,
}: {
  student: ClinicStudent | null;
  catalog: ClinicCatalog | null;
  issued: ClinicIssueConsentResponse | null;
  onIssue: (medicationCode: string) => void;
  onSign: () => void;
  busy: boolean;
}) {
  const [medication, setMedication] = useState("paracetamol");
  if (!student) return null;
  return (
    <section className="card" data-testid="clinic-consent">
      <h2>Medication consent</h2>
      <p className="muted">
        A signed, unexpired token is required before medication can be staged.
        Staff-assisted signing at the clinic desk is audited.
      </p>
      <div className="form-row">
        <label>
          Medication
          <select value={medication} onChange={(event) => setMedication(event.target.value)}>
            {(catalog?.medications ?? []).map((item) => (
              <option key={item.code} value={item.code}>{item.label}</option>
            ))}
            <option value="any">All medications</option>
          </select>
        </label>
        <button type="button" className="btn" disabled={busy} onClick={() => onIssue(medication)}>
          Issue consent link
        </button>
        {issued ? (
          <button type="button" className="btn btn-approve" disabled={busy} onClick={onSign}>
            Record parent signature
          </button>
        ) : null}
      </div>
      {issued ? (
        <div className="inline-message">
          <p><strong>One-time consent token</strong> (shown once — do not store):</p>
          <Token label="consent token">{issued.token}</Token>
          <p className="muted">Expires {formatClinicTime(issued.expires_at)} · {issued.policy_slug}</p>
        </div>
      ) : null}
    </section>
  );
}

function EpisodeCard({
  episode,
  canApprove,
  busy,
  onAction,
  onMedication,
  onAttendance,
  onNotify,
  onClose,
  onIncomplete,
  onReopen,
  onEvidence,
  onIncident,
  catalog,
  refusal,
}: {
  episode: ClinicEpisode | null;
  canApprove: boolean;
  busy: boolean;
  onAction: (code: string) => void;
  onMedication: (code: string, dose: string, route: string) => void;
  onAttendance: (effect: string, minutes: string) => void;
  onNotify: () => void;
  onClose: (outcome: string, reason: string, safeguarding: boolean) => void;
  onIncomplete: (reason: string) => void;
  onReopen: () => void;
  onEvidence: () => void;
  onIncident: () => void;
  catalog: ClinicCatalog | null;
  refusal: string | null;
}) {
  const [medication, setMedication] = useState("paracetamol");
  const [dose, setDose] = useState("5 ml");
  const [route, setRoute] = useState("oral");
  const [effect, setEffect] = useState("medical_excused");
  const [minutes, setMinutes] = useState("40");
  const [outcome, setOutcome] = useState("returned_to_class");
  const [reason, setReason] = useState("");
  const [safeguarding, setSafeguarding] = useState(false);
  const [incompleteReason, setIncompleteReason] = useState("");

  if (!episode) {
    return (
      <section className="card">
        <h2>Current episode</h2>
        <EmptyState title="No episode selected" detail="Open an episode or load one from the list." />
      </section>
    );
  }

  const completeness = episode.completeness;
  const recommendation = episode.recommendation;
  return (
    <section className="card" data-testid="clinic-episode">
      <div className="approval-detail-head">
        <div>
          <h2>Episode {episode.episode_id}</h2>
          <p className="muted">
            {formatClinicTime(episode.opened_at)} · {humanize(episode.presenting_complaint)} ·
            {" "}{humanize(episode.triage_level)} · {humanize(episode.arrival_source)}
          </p>
        </div>
        <StatusBadge tone={episodeStatusTone(episode.status)}>{episode.status}</StatusBadge>
      </div>
      {refusal ? (
        <div className="agent-refusal" role="alert" data-testid="clinic-refusal">
          <strong>REFUSED / {refusal}</strong>
        </div>
      ) : null}
      <div className="grid-2">
        <div>
          <h3>Recommendation</h3>
          <p>
            <StatusBadge tone="warning">
              {recommendation?.recommended_action ?? "human review"}
            </StatusBadge>{" "}
            <span className="muted">Human decision required.</span>
          </p>
          <ul>
            {(recommendation?.why ?? []).map((item) => <li key={item}>{item}</li>)}
          </ul>
          <p className="muted">
            Policy: {String(recommendation?.policy_clause?.policy_title ?? "—")} §
            {String(recommendation?.policy_clause?.clause_number ?? "—")}
          </p>
        </div>
        <div>
          <h3>Completeness</h3>
          <ul className="check-list" data-testid="clinic-completeness">
            {(completeness?.checks ?? []).map((check) => (
              <li key={check.code}>
                <StatusBadge tone={check.ok ? "good" : "critical"}>
                  {check.ok ? "Pass" : "Missing"}
                </StatusBadge>
                <span>
                  <strong>{completenessLabel(check.code)}.</strong> {check.detail}
                </span>
              </li>
            ))}
          </ul>
          {episode.notification_approval_id ? (
            <p>
              Notification: {canApprove ? (
                <Link to={clinicApprovalHref(episode.notification_approval_id) ?? "/approvals"}
                      data-testid="clinic-approval-link">
                  {episode.notification_approval_id}
                </Link>
              ) : (
                <span>{episode.notification_approval_id} (awaiting a principal)</span>
              )}
            </p>
          ) : null}
          {episode.attendance_approval_id ? (
            <p>Attendance approval: {episode.attendance_approval_id}</p>
          ) : null}
        </div>
      </div>

      <h3>Actions</h3>
      <div className="button-row">
        {["rest", "first_aid", "return_to_class"].map((code) => (
          <button key={code} type="button" className="btn" disabled={busy}
                  onClick={() => onAction(code)}>
            {humanize(code)}
          </button>
        ))}
        <button type="button" className="btn" disabled={busy} data-testid="clinic-attendance"
                onClick={() => onAttendance(effect, minutes)}>
          Stage attendance
        </button>
        <button type="button" className="btn" disabled={busy} data-testid="clinic-notify"
                onClick={onNotify}>
          Draft parent message
        </button>
        <button type="button" className="btn" disabled={busy} data-testid="clinic-evidence-build"
                onClick={onEvidence}>
          Build evidence pack
        </button>
        <button type="button" className="btn" disabled={busy} onClick={onIncident}>
          Incident draft
        </button>
      </div>

      <div className="form-row">
        <label>
          Attendance effect
          <select value={effect} onChange={(event) => setEffect(event.target.value)}>
            {(catalog?.attendance_effects ?? ["none"]).map((value) => (
              <option key={value} value={value}>{humanize(value)}</option>
            ))}
          </select>
        </label>
        <label>
          Minutes
          <input value={minutes} onChange={(event) => setMinutes(event.target.value)} inputMode="numeric" />
        </label>
      </div>

      <h3>Medication</h3>
      <div className="form-row">
        <label>
          Medication
          <select value={medication} onChange={(event) => setMedication(event.target.value)}
                  data-testid="clinic-medication">
            {(catalog?.medications ?? []).map((item) => (
              <option key={item.code} value={item.code}>{item.label}</option>
            ))}
          </select>
        </label>
        <label>
          Dose
          <input value={dose} onChange={(event) => setDose(event.target.value)} />
        </label>
        <label>
          Route
          <select value={route} onChange={(event) => setRoute(event.target.value)}>
            {(catalog?.medication_routes ?? ["oral"]).map((value) => (
              <option key={value} value={value}>{humanize(value)}</option>
            ))}
          </select>
        </label>
        <button type="button" className="btn btn-primary" disabled={busy}
                data-testid="clinic-medication-submit"
                onClick={() => onMedication(medication, dose, route)}>
          Stage medication
        </button>
      </div>

      <h3>Close or correct</h3>
      <div className="form-row">
        <label>
          Outcome
          <select value={outcome} onChange={(event) => setOutcome(event.target.value)}>
            {(catalog?.outcomes ?? ["returned_to_class"]).map((value) => (
              <option key={value} value={value}>{humanize(value)}</option>
            ))}
          </select>
        </label>
        <label>
          Disposition reason
          <input value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        <label className="force-row">
          <input type="checkbox" checked={safeguarding}
                 onChange={(event) => setSafeguarding(event.target.checked)} />
          Safeguarding flag
        </label>
        <button type="button" className="btn btn-approve" disabled={busy}
                data-testid="clinic-close"
                onClick={() => onClose(outcome, reason, safeguarding)}>
          Close episode
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy}
                onClick={() => onIncomplete(incompleteReason || "Incomplete record")}>
          Mark incomplete
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={onReopen}>
          Reopen
        </button>
      </div>
      <label>
        Incomplete reason
        <input value={incompleteReason} onChange={(event) => setIncompleteReason(event.target.value)} />
      </label>

      <h3>Recorded rows</h3>
      <p className="muted">
        {episode.observations?.length ?? 0} observation(s) · {episode.actions?.length ?? 0} action(s) ·{" "}
        {episode.medications?.length ?? 0} medication row(s)
      </p>
      <JsonBlock value={{
        observations: episode.observations,
        actions: episode.actions,
        medications: episode.medications,
      }} label="Episode detail" />
    </section>
  );
}

function RecentEpisodesCard({
  rows,
  onOpen,
}: {
  rows: ClinicEpisode[];
  onOpen: (episode: ClinicEpisode) => void;
}) {
  return (
    <section className="card">
      <h2>Recent episodes</h2>
      <DataTable<ClinicEpisode>
        columns={[
          { key: "episode_id", header: "Episode" },
          { key: "student", header: "Student", render: (row) => (
            `${String(row.first_name ?? "")} ${String(row.last_name ?? "")}`.trim()
            || `Student ${row.student_id}`
          ) },
          { key: "presenting_complaint", header: "Complaint", render: (row) => humanize(row.presenting_complaint) },
          { key: "triage_level", header: "Triage", render: (row) => humanize(row.triage_level) },
          { key: "status", header: "Status", render: (row) => (
            <StatusBadge tone={episodeStatusTone(row.status)}>{row.status}</StatusBadge>
          ) },
          { key: "opened_at", header: "Opened", render: (row) => formatClinicTime(row.opened_at) },
          { key: "open", header: "Action", render: (row) => (
            <button type="button" className="btn btn-ghost" onClick={() => onOpen(row)}>
              Open
            </button>
          ) },
        ]}
        rows={rows}
        rowKey={(row) => String(row.episode_id)}
        empty="No clinic episodes yet."
      />
    </section>
  );
}

function PatternsCard({
  data,
  busy,
  onCreateFollowup,
  followups,
  onCompleteFollowup,
}: {
  data: ClinicPatternResponse | null;
  busy: boolean;
  onCreateFollowup: (pattern: ClinicPattern) => void;
  followups: ClinicFollowup[];
  onCompleteFollowup: (followupId: number) => void;
}) {
  return (
    <section className="card" data-testid="clinic-patterns">
      <h2>Patterns — human review only</h2>
      <p className="muted">
        Repeat visits, outbreak clusters, safeguarding/injury repetition, incomplete episodes and
        absence correlation. Nothing here sends, accuses or diagnoses.
      </p>
      {!data ? <EmptyState title="No pattern scan yet." /> : (
        <DataTable<ClinicPattern>
          columns={[
            { key: "severity", header: "Severity", render: (row) => (
              <StatusBadge tone={patternTone(row.severity)}>{row.severity}</StatusBadge>
            ) },
            { key: "title", header: "Pattern" },
            { key: "detail", header: "Evidence", render: (row) => truncate(row.detail, 140) },
            { key: "owner", header: "Owner", render: (row) => humanize(row.recommended_owner) },
            { key: "followup", header: "Action", render: (row) => (
              <button type="button" className="btn btn-ghost" disabled={busy}
                      data-testid="clinic-followup"
                      onClick={() => onCreateFollowup(row)}>
                Create follow-up
              </button>
            ) },
          ]}
          rows={data.patterns}
          rowKey={(row) => row.pattern_id}
          empty="No patterns in this window."
          caption={`${data.patterns.length} pattern(s)`}
        />
      )}
      <h3>Open follow-ups</h3>
      <DataTable<ClinicFollowup>
        columns={[
          { key: "due_date", header: "Due" },
          { key: "reason_code", header: "Reason", render: (row) => humanize(row.reason_code) },
          { key: "owner", header: "Owner", render: (row) => humanize(row.owner) },
          { key: "student_id", header: "Student", render: (row) => row.student_id ?? "cluster" },
          { key: "complete", header: "Action", render: (row) => (
            <button type="button" className="btn btn-ghost" disabled={busy}
                    onClick={() => onCompleteFollowup(row.followup_id)}>
              Complete
            </button>
          ) },
        ]}
        rows={followups}
        rowKey={(row) => String(row.followup_id)}
        empty="No open follow-ups."
      />
    </section>
  );
}

export function Clinic() {
  const { user } = useAuth();
  const canApprove = Boolean(user?.permissions.includes("approvals"));
  const [query, setQuery] = useState("");
  const [searchNonce, setSearchNonce] = useState(0);
  const [studentId, setStudentId] = useState<number | null>(null);
  const [episodeId, setEpisodeId] = useState<number | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [issuedConsent, setIssuedConsent] = useState<ClinicIssueConsentResponse | null>(null);
  const [evidence, setEvidence] = useState<ClinicEvidencePack | null>(null);
  const [incident, setIncident] = useState<ClinicIncidentReport | null>(null);
  const [lastApprovalId, setLastApprovalId] = useState<string | null>(null);

  const catalogState = useAsync<{ catalog: ClinicCatalog }>(
    () => api.clinicCatalog(), []);
  const studentState = useAsync<{ students: ClinicStudent[] }>(
    () => api.clinicStudents({ query, limit: 25 }), [searchNonce]);
  const summaryState = useAsync<ClinicStudentSummaryResponse | null>(
    () => (studentId ? api.clinicStudent(studentId) : Promise.resolve(null)),
    [studentId, refresh]);
  const episodeState = useAsync<{ episode: ClinicEpisode } | null>(
    () => (episodeId ? api.clinicEpisode(episodeId) : Promise.resolve(null)),
    [episodeId, refresh]);
  const patternState = useAsync<ClinicPatternResponse>(
    () => api.clinicPatterns({ days: 30 }), [refresh]);
  const followupState = useAsync<{ followups: ClinicFollowup[] }>(
    () => api.clinicFollowups({ status: "OPEN" }), [refresh]);
  const episodesState = useAsync<{ episodes: ClinicEpisode[] }>(
    () => api.clinicEpisodes({ limit: 25 }), [refresh]);

  const catalog = catalogState.data?.catalog ?? null;
  const students = studentState.data?.students ?? [];
  const summary = summaryState.data ?? null;
  const student = summary?.student
    ?? students.find((item) => item.student_id === studentId)
    ?? null;
  const episode = episodeState.data?.episode ?? null;
  const patterns = patternState.data ?? null;
  const followups = followupState.data?.followups ?? [];
  const recentEpisodes = episodesState.data?.episodes ?? [];

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setMessage(null);
    setRefusal(null);
    try {
      await fn();
      setRefresh((value) => value + 1);
    } catch (problem) {
      const code = clinicErrorCode(problem);
      if (code) setRefusal(code);
      setMessage(clinicErrorMessage(problem));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <PageHeader
        title="Clinic desk"
        subtitle="Closed episodes, approval-gated consequences, and patterns that need a human."
        actions={
          <button type="button" className="btn" onClick={() => setRefresh((v) => v + 1)}>
            Refresh
          </button>
        }
      />

      {catalogState.error ? <ErrorState error={catalogState.error} /> : null}
      {message ? <p className="inline-message" role="status">{message}</p> : null}
      {lastApprovalId ? (
        <p>
          Awaiting human approval:{" "}
          {canApprove ? (
            <Link to={clinicApprovalHref(lastApprovalId) ?? "/approvals"}
                  data-testid="clinic-approval-link">
              {lastApprovalId}
            </Link>
          ) : <Token label="approval id">{lastApprovalId}</Token>}
        </p>
      ) : null}

      <section className="card">
        <h2>Find a student</h2>
        <form className="form-row" onSubmit={(event) => {
          event.preventDefault();
          setSearchNonce((value) => value + 1);
        }}>
          <label>
            Name or student id
            <input value={query} onChange={(event) => setQuery(event.target.value)}
                   data-testid="clinic-student-search" placeholder="Amina, CLINIC-DEMO-001…" />
          </label>
          <button type="submit" className="btn btn-primary">Search</button>
        </form>
        {studentState.loading ? <Loading label="Searching students…" /> : null}
        {studentState.error ? <ErrorState error={studentState.error} /> : null}
        <DataTable<ClinicStudent>
          columns={[
            { key: "student_id", header: "ID" },
            { key: "name", header: "Student", render: (row) => `${row.first_name} ${row.last_name}` },
            { key: "grade_level", header: "Grade" },
            { key: "select", header: "Action", render: (row) => (
              <button type="button" className="btn btn-ghost"
                      data-testid="clinic-student-select"
                      onClick={() => { setStudentId(row.student_id); setEpisodeId(null); setIssuedConsent(null); }}>
                Open record
              </button>
            ) },
          ]}
          rows={students}
          rowKey={(row) => String(row.student_id)}
          empty="No students matched. Try the seeded clinic demo students."
        />
      </section>

      <div className="grid-2">
        <PatientCard
          student={student}
          summary={summary}
          catalog={catalog}
          busy={busy}
          onOpen={(body) => void run(async () => {
            const opened = await api.clinicEpisodeOpen(body);
            setEpisodeId(opened.episode.episode_id);
            setMessage(`Episode ${opened.episode.episode_id} opened.`);
          })}
        />
        <ConsentCard
          student={student}
          catalog={catalog}
          issued={issuedConsent}
          busy={busy}
          onIssue={(medicationCode) => void run(async () => {
            if (!studentId) return;
            const issued = await api.clinicConsentIssue(studentId, { medication_code: medicationCode });
            setIssuedConsent(issued);
            setMessage(`Consent token issued for ${issued.policy_slug}.`);
          })}
          onSign={() => void run(async () => {
            if (!issuedConsent) return;
            await api.signConsent(issuedConsent.token, true, "Parent at clinic desk");
            setIssuedConsent(null);
            setMessage("Parent signature recorded. Consent is now active.");
          })}
        />
      </div>

      <RecentEpisodesCard
        rows={recentEpisodes}
        onOpen={(row) => {
          setStudentId(row.student_id);
          setEpisodeId(row.episode_id);
          setLastApprovalId(null);
        }}
      />

      <EpisodeCard
        episode={episode}
        canApprove={canApprove}
        busy={busy}
        catalog={catalog}
        refusal={refusal}
        onAction={(code) => void run(async () => {
          if (!episodeId) return;
          await api.clinicActionAdd(episodeId, { action_code: code, detail: {} });
          setMessage(`${humanize(code)} recorded.`);
        })}
        onMedication={(code, dose, route) => void run(async () => {
          if (!episodeId) return;
          const result = await api.clinicActionAdd(episodeId, {
            action_code: "medication", medication_code: code, dose, route,
          });
          const approvalId = String(result.approval_id ?? "");
          if (approvalId) setLastApprovalId(approvalId);
          setMessage(`Medication staged for human approval${approvalId ? ` (${approvalId})` : ""}.`);
        })}
        onAttendance={(effect, minutes) => void run(async () => {
          if (!episodeId) return;
          const result = await api.clinicAttendanceStage(episodeId, {
            effect, minutes_present: minutes ? Number(minutes) : null,
          });
          const approvalId = String(result.approval_id ?? "");
          if (approvalId) setLastApprovalId(approvalId);
          setMessage(`Attendance staged: ${approvalId}`);
        })}
        onNotify={() => void run(async () => {
          if (!episodeId) return;
          const result = await api.clinicNotifyStage(episodeId, {
            channel: "email",
            priority: episode?.triage_level === "routine" ? "ROUTINE" : "URGENT_COMPLIANCE",
          });
          const approvalId = String(result.approval_id ?? "");
          if (approvalId) setLastApprovalId(approvalId);
          setMessage(`Parent message staged: ${approvalId}`);
        })}
        onClose={(outcome, reason, safeguarding) => void run(async () => {
          if (!episodeId) return;
          const result = await api.clinicClose(episodeId, {
            outcome, disposition_reason: reason || null, safeguarding_flag: safeguarding,
          });
          setMessage(`Episode ${result.episode.episode_id} closed with hash ${String(result.episode.episode_hash ?? "").slice(0, 12)}.`);
        })}
        onIncomplete={(reason) => void run(async () => {
          if (!episodeId) return;
          await api.clinicMarkIncomplete(episodeId, reason);
          setMessage("Episode marked INCOMPLETE with a reason.");
        })}
        onReopen={() => void run(async () => {
          if (!episodeId) return;
          await api.clinicReopen(episodeId);
          setMessage("Episode reopened.");
        })}
        onEvidence={() => void run(async () => {
          const pack = await api.clinicEvidencePack({
            student_id: studentId ?? undefined,
          });
          setEvidence(pack);
        })}
        onIncident={() => void run(async () => {
          if (!episodeId) return;
          const report = await api.clinicIncident(episodeId);
          setIncident(report);
        })}
      />

      {evidence ? (
        <section className="card" data-testid="clinic-evidence">
          <h2>Evidence pack</h2>
          <p><strong>SHA-256:</strong> <Token label="evidence pack hash">{evidence.pack_hash}</Token></p>
          <div className="stat-row">
            <StatTile label="Episodes" value={evidence.counts.episodes ?? 0} />
            <StatTile label="Closed" value={evidence.counts.closed ?? 0} />
            <StatTile label="Medication" value={evidence.counts.medication_administrations ?? 0} />
            <StatTile label="Patterns" value={evidence.counts.patterns ?? 0} />
          </div>
          <JsonBlock value={evidence} label="Evidence pack JSON" />
        </section>
      ) : null}

      {incident ? (
        <section className="card">
          <h2>Incident draft — {incident.incident_ref}</h2>
          <p className="muted">Draft only. Human review required. Hash {incident.hash.slice(0, 12)}…</p>
          <JsonBlock value={incident} label="Incident draft JSON" />
        </section>
      ) : null}

      <PatternsCard
        data={patterns}
        busy={busy}
        followups={followups}
        onCreateFollowup={(pattern) => void run(async () => {
          const mapping = FOLLOWUP_REASON[pattern.kind] ?? {
            source: "manual", reason_code: "CLINIC_FOLLOW_UP",
          };
          await api.clinicFollowupCreate({
            student_id: pattern.student_id ?? undefined,
            episode_id: pattern.episode_ids[0] ?? undefined,
            source: mapping.source,
            reason_code: mapping.reason_code,
            reason: pattern.detail,
            detail: pattern.counts,
            owner: pattern.recommended_owner,
            due_date: todayPlus(3),
          });
          setMessage(`Follow-up created for ${pattern.title}.`);
        })}
        onCompleteFollowup={(followupId) => void run(async () => {
          await api.clinicFollowupComplete(followupId);
          setMessage(`Follow-up ${followupId} completed.`);
        })}
      />
    </div>
  );
}
