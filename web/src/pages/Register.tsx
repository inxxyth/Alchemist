import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  api,
  type ClassUpdateChannel,
  type ClassUpdateStageRequest,
  type ClassUpdateStageResponse,
  type RegisterDiscrepancy,
  type RegisterEntry,
  type RegisterResponse,
  type RegisterStatus,
} from "../api/client";
import { EmptyState, ErrorState, Loading, PageHeader } from "../components/Ui";
import { formatTimestamp, humanize } from "../lib/format";

/**
 * Morning register (Teacher Sector Spec Step 1, §4/§7): one tap per child.
 * Tapping a child's status pill cycles present → absent → late → excused →
 * clear. Pure helpers are exported so the cycle, the save payload and the
 * discrepancy wording are testable without a DOM (the repo's vitest setup
 * runs in a node environment).
 */
export const REGISTER_CYCLE: readonly (RegisterStatus | null)[] = [
  null,
  "present",
  "absent",
  "late",
  "excused",
];

export function nextRegisterStatus(
  current: RegisterStatus | null | undefined,
): RegisterStatus | null {
  const index = REGISTER_CYCLE.indexOf(current ?? null);
  return REGISTER_CYCLE[(index + 1) % REGISTER_CYCLE.length];
}

export type RegisterDrafts = Record<number, RegisterStatus | null>;

export function draftFromStudents(
  students: RegisterResponse["students"],
): RegisterDrafts {
  const drafts: RegisterDrafts = {};
  for (const student of students) drafts[student.student_id] = student.status;
  return drafts;
}

export function markedCount(
  students: RegisterResponse["students"],
  drafts: RegisterDrafts,
): number {
  return students.filter((student) => drafts[student.student_id] != null).length;
}

export function progressLabel(
  students: RegisterResponse["students"],
  drafts: RegisterDrafts,
): string {
  return `${markedCount(students, drafts)} of ${students.length} marked`;
}

/**
 * Entries to post: marked children only. When `touched` is given, only
 * children the teacher actually tapped are posted, so an untouched office
 * (SIS/clinic) status keeps its own provenance instead of being silently
 * re-stamped as a teacher mark.
 */
export function buildRegisterEntries(
  students: RegisterResponse["students"],
  drafts: RegisterDrafts,
  touched?: ReadonlySet<number>,
): RegisterEntry[] {
  const entries: RegisterEntry[] = [];
  for (const student of students) {
    const status = drafts[student.student_id];
    if (status == null) continue;
    if (touched && !touched.has(student.student_id)) continue;
    entries.push({ student_id: student.student_id, status });
  }
  return entries;
}

export function studentName(
  students: RegisterResponse["students"],
  studentId: number,
): string {
  return students.find((student) => student.student_id === studentId)?.name
    ?? `Student ${studentId}`;
}

function conflictLine(name: string, system: string, teacher: string): string {
  return `Office system had ${name} ${system}; you marked ${teacher} — office will check.`;
}

/**
 * Plain-English discrepancy lines (§4: conflict = flag, not overwrite).
 * A tapped draft wins over the server's teacher_status; an untouched
 * office row is still flagged as not yet confirmed by the teacher.
 */
export function discrepancyMessages(
  students: RegisterResponse["students"],
  discrepancies: RegisterDiscrepancy[],
  drafts: RegisterDrafts,
  touched: ReadonlySet<number>,
): string[] {
  const lines: string[] = [];
  const covered = new Set<number>();
  for (const discrepancy of discrepancies) {
    covered.add(discrepancy.student_id);
    const system = discrepancy.system_status;
    if (!system) continue;
    const name = studentName(students, discrepancy.student_id);
    const teacher = touched.has(discrepancy.student_id)
      ? drafts[discrepancy.student_id] ?? null
      : discrepancy.teacher_status;
    if (teacher && teacher !== system) {
      lines.push(conflictLine(name, system, teacher));
    } else if (!teacher) {
      lines.push(
        `Office system had ${name} ${system} — tap the status to confirm it or mark something different; the office will check any difference.`,
      );
    }
  }
  for (const student of students) {
    if (covered.has(student.student_id)) continue;
    if (!touched.has(student.student_id)) continue;
    const draft = drafts[student.student_id];
    if (
      draft && student.status && student.source
      && student.source !== "teacher_register" && draft !== student.status
    ) {
      lines.push(conflictLine(student.name, student.status, draft));
    }
  }
  return lines;
}

export function skippedReasonText(reason: string): string {
  switch (reason) {
    case "out_of_scope":
      return "not in your class list";
    case "invalid_status":
      return "that status could not be saved";
    default:
      return humanize(reason).toLowerCase();
  }
}

export function lockMessage(data: RegisterResponse): string | null {
  if (data.editable) return null;
  return data.lock_at
    ? `This register locked at ${formatTimestamp(data.lock_at)}. Ask the front office to make a correction.`
    : "This register is locked. Ask the front office to make a correction.";
}

function pillClass(status: RegisterStatus | null): string {
  switch (status) {
    case "present":
      return "btn btn-approve";
    case "absent":
      return "btn btn-reject";
    case null:
      return "btn btn-ghost";
    default:
      return "btn";
  }
}

/**
 * Daily class update (Teacher Sector Spec Step 3, §6) — embedded in the
 * register screen: §7 defines no separate screen for it, and the morning
 * register is the teacher's daily task surface. Staging creates ONE pending
 * family-domain approval via `stageClassUpdate`; nothing is sent here.
 */
export const CLASS_UPDATE_MAX_BULLETS = 10;
export const CLASS_UPDATE_MAX_BULLET_LENGTH = 280;
export const CLASS_UPDATE_EXAMPLES = [
  "Maths: fractions worksheet page 12",
  "Library books due tomorrow",
] as const;

/** Grade tokens the register already loaded: class tokens first, else student grades. */
export function gradeOptionsFromRegister(
  data: Pick<RegisterResponse, "classes" | "students">,
): string[] {
  const fromClasses = [
    ...new Set((data.classes ?? []).map((token) => String(token).trim()).filter(Boolean)),
  ];
  if (fromClasses.length > 0) return fromClasses;
  const grades = new Set<string>();
  for (const student of data.students ?? []) {
    if (student.grade_level != null && String(student.grade_level).trim()) {
      grades.add(String(student.grade_level).trim());
    }
  }
  return [...grades];
}

export function defaultClassUpdateGrade(
  data: Pick<RegisterResponse, "classes" | "students">,
): string {
  return gradeOptionsFromRegister(data)[0] ?? "";
}

export function addClassUpdateBullet(bullets: string[]): string[] {
  return bullets.length >= CLASS_UPDATE_MAX_BULLETS
    ? [...bullets]
    : [...bullets, ""];
}

export function removeClassUpdateBullet(bullets: string[], index: number): string[] {
  const next = bullets.filter((_, i) => i !== index);
  return next.length > 0 ? next : [""];
}

export function setClassUpdateBullet(
  bullets: string[],
  index: number,
  value: string,
): string[] {
  return bullets.map((bullet, i) =>
    i === index ? value.slice(0, CLASS_UPDATE_MAX_BULLET_LENGTH) : bullet,
  );
}

export function buildClassUpdatePayload(input: {
  gradeLevel: string;
  bullets: string[];
  channel: ClassUpdateChannel;
}): ClassUpdateStageRequest {
  return {
    grade_level: input.gradeLevel.trim(),
    bullets: input.bullets.map((bullet) => bullet.trim()).filter(Boolean),
    channel: input.channel,
  };
}

export function canStageClassUpdate(input: {
  gradeLevel: string;
  bullets: string[];
  submitting: boolean;
}): boolean {
  const payload = buildClassUpdatePayload({
    gradeLevel: input.gradeLevel,
    bullets: input.bullets,
    channel: "email",
  });
  return (
    !input.submitting
    && payload.grade_level.length > 0
    && payload.bullets.length > 0
    && payload.bullets.length <= CLASS_UPDATE_MAX_BULLETS
    && payload.bullets.every(
      (bullet) => bullet.length <= CLASS_UPDATE_MAX_BULLET_LENGTH,
    )
  );
}

export interface ClassUpdateViewProps {
  gradeOptions: string[];
  gradeLevel: string;
  bullets: string[];
  channel: ClassUpdateChannel;
  submitting: boolean;
  error: string | null;
  result: ClassUpdateStageResponse | null;
  onGradeChange: (gradeLevel: string) => void;
  onBulletChange: (index: number, value: string) => void;
  onAddBullet: () => void;
  onRemoveBullet: (index: number) => void;
  onChannelChange: (channel: ClassUpdateChannel) => void;
  onSubmit: () => void;
}

/** Presentational daily class update composer; state/fetching live in `ClassUpdate`. */
export function ClassUpdateView({
  gradeOptions,
  gradeLevel,
  bullets,
  channel,
  submitting,
  error,
  result,
  onGradeChange,
  onBulletChange,
  onAddBullet,
  onRemoveBullet,
  onChannelChange,
  onSubmit,
}: ClassUpdateViewProps) {
  const canSubmit = canStageClassUpdate({ gradeLevel, bullets, submitting });
  return (
    <section className="card" aria-label="Today's class update">
      <h2>Today's class update</h2>
      <p className="muted">
        One message for the whole class. It goes to the office for approval
        first — nothing is sent until an approver confirms it.
      </p>

      {gradeOptions.length > 0 ? (
        <p>
          <label htmlFor="class-update-grade">
            Grade{" "}
            <select
              id="class-update-grade"
              aria-label="Grade"
              value={gradeLevel}
              disabled={submitting}
              onChange={(event) => onGradeChange(event.target.value)}
            >
              {gradeOptions.map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
        </p>
      ) : (
        <p>
          <label htmlFor="class-update-grade">
            Grade{" "}
            <input
              id="class-update-grade"
              aria-label="Grade"
              placeholder="e.g. 3"
              value={gradeLevel}
              disabled={submitting}
              onChange={(event) => onGradeChange(event.target.value)}
              style={{ minHeight: 44 }}
            />
          </label>{" "}
          <span className="muted">
            No class assigned yet — ask the front office which grade to use.
          </span>
        </p>
      )}

      <p>
        <strong>Today's bullets</strong>{" "}
        <span className="muted">(up to {CLASS_UPDATE_MAX_BULLETS})</span>
      </p>
      <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
        {bullets.map((bullet, index) => (
          <li
            key={index}
            style={{
              display: "flex",
              alignItems: "center",
              gap: "0.5rem",
              minHeight: 44,
              padding: "0.35rem 0",
            }}
          >
            <label htmlFor={`class-update-bullet-${index}`}>
              Bullet {index + 1}
            </label>
            <input
              id={`class-update-bullet-${index}`}
              aria-label={`Bullet ${index + 1}`}
              type="text"
              maxLength={CLASS_UPDATE_MAX_BULLET_LENGTH}
              placeholder={
                CLASS_UPDATE_EXAMPLES[index % CLASS_UPDATE_EXAMPLES.length]
              }
              value={bullet}
              disabled={submitting}
              onChange={(event) => onBulletChange(index, event.target.value)}
              style={{ flex: 1, minHeight: 44 }}
            />
            <span
              className="muted"
              aria-label={`${bullet.length} of ${CLASS_UPDATE_MAX_BULLET_LENGTH} characters`}
            >
              {bullet.length}/{CLASS_UPDATE_MAX_BULLET_LENGTH}
            </span>
            <button
              type="button"
              className="btn btn-ghost"
              aria-label={`Remove bullet ${index + 1}`}
              disabled={bullets.length <= 1 || submitting}
              onClick={() => onRemoveBullet(index)}
              style={{ minHeight: 44 }}
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
      <p>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={bullets.length >= CLASS_UPDATE_MAX_BULLETS || submitting}
          onClick={onAddBullet}
          style={{ minHeight: 44 }}
        >
          Add bullet
        </button>{" "}
        <span className="muted">
          {bullets.length}/{CLASS_UPDATE_MAX_BULLETS} bullets
        </span>
      </p>

      <p>
        <label htmlFor="class-update-channel">
          Channel{" "}
          <select
            id="class-update-channel"
            aria-label="Channel"
            value={channel}
            disabled={submitting}
            onChange={(event) =>
              onChannelChange(event.target.value as ClassUpdateChannel)
            }
          >
            <option value="email">Email</option>
            <option value="whatsapp">WhatsApp</option>
          </select>
        </label>
      </p>
      <p className="muted">
        Sent from the school's official channel after office approval — never
        your personal phone.
      </p>

      {error ? (
        <p className="refusal" role="alert">
          {error}
        </p>
      ) : null}

      {result ? (
        <div className="card" role="status">
          <strong>
            Waiting for office approval — nothing sent yet.{" "}
            {result.recipient_count}{" "}
            {result.recipient_count === 1 ? "family" : "families"} will get it
            once approved.
          </strong>
          <p className="muted">Approval ID: {result.approval_id}</p>
          <Link className="btn btn-ghost" to="/approvals">
            View in Approvals
          </Link>
        </div>
      ) : null}

      <div style={{ marginTop: "0.75rem" }}>
        <button
          type="button"
          className="btn btn-primary"
          data-testid="class-update-submit"
          disabled={!canSubmit}
          onClick={onSubmit}
          style={{ minHeight: 44, minWidth: 160 }}
        >
          {submitting ? "Sending for approval…" : "Send for approval"}
        </button>{" "}
        {!canSubmit && !submitting ? (
          <span className="muted">
            Add at least one bullet (and a grade) to send for approval.
          </span>
        ) : null}
      </div>
    </section>
  );
}

/** Stateful daily class update composer bound to the loaded register. */
export function ClassUpdate({ data }: { data: RegisterResponse }) {
  const gradeOptions = gradeOptionsFromRegister(data);
  const [gradeLevel, setGradeLevel] = useState(() => defaultClassUpdateGrade(data));
  const [bullets, setBullets] = useState<string[]>([""]);
  const [channel, setChannel] = useState<ClassUpdateChannel>("email");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ClassUpdateStageResponse | null>(null);

  // Keep the grade inside the loaded class options when the register reloads.
  useEffect(() => {
    if (gradeOptions.length > 0 && !gradeOptions.includes(gradeLevel)) {
      setGradeLevel(gradeOptions[0]);
    }
  }, [gradeOptions, gradeLevel]);

  async function handleSubmit() {
    if (!canStageClassUpdate({ gradeLevel, bullets, submitting })) return;
    const payload = buildClassUpdatePayload({ gradeLevel, bullets, channel });
    setSubmitting(true);
    setError(null);
    setResult(null);
    try {
      const response = await api.stageClassUpdate(payload);
      setResult(response);
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : "The class update could not be sent for approval. Nothing was sent — check the bullets and try again.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ClassUpdateView
      gradeOptions={gradeOptions}
      gradeLevel={gradeLevel}
      bullets={bullets}
      channel={channel}
      submitting={submitting}
      error={error}
      result={result}
      onGradeChange={setGradeLevel}
      onBulletChange={(index, value) =>
        setBullets((previous) => setClassUpdateBullet(previous, index, value))
      }
      onAddBullet={() => setBullets((previous) => addClassUpdateBullet(previous))}
      onRemoveBullet={(index) =>
        setBullets((previous) => removeClassUpdateBullet(previous, index))
      }
      onChannelChange={setChannel}
      onSubmit={() => void handleSubmit()}
    />
  );
}

export interface RegisterViewProps {
  data: RegisterResponse;
  drafts: RegisterDrafts;
  touched: ReadonlySet<number>;
  saving: boolean;
  saveError: string | null;
  savedMessage: string | null;
  skipped: Array<{ student_id: number; reason: string }>;
  extraDiscrepancies: RegisterDiscrepancy[];
  onCycle: (studentId: number) => void;
  onSave: () => void;
  onDateChange: (date: string) => void;
}

/** Presentational register screen; state and fetching live in `Register`. */
export function RegisterView({
  data,
  drafts,
  touched,
  saving,
  saveError,
  savedMessage,
  skipped,
  extraDiscrepancies,
  onCycle,
  onSave,
  onDateChange,
}: RegisterViewProps) {
  const students = data.students ?? [];
  const editable = data.editable;
  const lock = lockMessage(data);
  const entries = buildRegisterEntries(students, drafts, touched);
  const marked = markedCount(students, drafts);
  const total = students.length;
  const byStudent = new Map<number, RegisterDiscrepancy>();
  for (const discrepancy of data.discrepancies ?? []) {
    byStudent.set(discrepancy.student_id, discrepancy);
  }
  for (const discrepancy of extraDiscrepancies) {
    byStudent.set(discrepancy.student_id, discrepancy);
  }
  const discrepancies = discrepancyMessages(
    students,
    [...byStudent.values()],
    drafts,
    touched,
  );
  const percent = total > 0 ? Math.round((marked / total) * 100) : 0;

  return (
    <div className="page">
      <PageHeader
        title="Morning register"
        subtitle={`${data.date}${data.classes?.length ? ` · Class ${data.classes.join(", ")}` : ""}`}
        actions={
          <label htmlFor="register-date">
            Date
            <input
              id="register-date"
              type="date"
              value={data.date}
              onChange={(event) => onDateChange(event.target.value)}
            />
          </label>
        }
      />

      <section className="card" aria-label="Register progress">
        <p>
          <strong>{progressLabel(students, drafts)}</strong>
        </p>
        <div
          className="progress-rail"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={total}
          aria-valuenow={marked}
          aria-label="Children marked"
        >
          <span style={{ width: `${percent}%` }} />
        </div>
        <p className="muted">
          Tap a child's status to change it: present, absent, late, excused,
          clear.
        </p>
      </section>

      {discrepancies.length > 0 ? (
        <div className="refusal" role="alert">
          <strong>Office check needed</strong>
          <ul>
            {discrepancies.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {total === 0 ? (
        <EmptyState
          title="No class assigned yet — ask the front office"
          detail="Your class list is empty for this date. If you should have a class, ask the front office to assign you one. Nothing was marked or sent."
        />
      ) : (
        <section className="card" aria-label="Class register">
          <ul style={{ listStyle: "none", margin: 0, padding: 0 }}>
            {students.map((student) => {
              const status = drafts[student.student_id] ?? null;
              const officeStatus = student.source
                && student.source !== "teacher_register"
                && student.status
                ? student.status
                : null;
              return (
                <li
                  key={student.student_id}
                  data-testid={`register-row-${student.student_id}`}
                  data-marked={status ? "true" : "false"}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.75rem",
                    minHeight: 44,
                    padding: "0.35rem 0",
                  }}
                >
                  <span>
                    <strong>{student.name}</strong>{" "}
                    {student.grade_level != null ? (
                      <span className="muted">Grade {student.grade_level}</span>
                    ) : null}
                    <br />
                    <span className="muted">
                      {officeStatus
                        ? `Office system: ${humanize(officeStatus)}`
                        : status
                          ? humanize(status)
                          : "Not marked yet"}
                    </span>
                  </span>
                  <button
                    type="button"
                    className={pillClass(status)}
                    data-testid={`register-status-${student.student_id}`}
                    data-status={status ?? "unmarked"}
                    disabled={!editable || saving}
                    onClick={() => onCycle(student.student_id)}
                    aria-label={`${student.name}: ${status ? humanize(status) : "not marked"}. Tap to change status.`}
                    style={{
                      minHeight: 44,
                      minWidth: 136,
                      ...(status == null ? { borderStyle: "dashed" } : {}),
                    }}
                  >
                    {status ? humanize(status) : "Tap to mark"}
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {lock ? (
        <p className="refusal" role="alert">
          {lock}
        </p>
      ) : null}
      {saveError ? (
        <p className="refusal" role="alert">
          {saveError}
        </p>
      ) : null}
      {savedMessage ? (
        <p className="refusal" role="status">
          <strong>{savedMessage}</strong>
        </p>
      ) : null}
      {skipped.length > 0 ? (
        <div className="refusal" role="alert">
          <strong>Not saved</strong>
          <ul>
            {skipped.map((row) => (
              <li key={row.student_id}>
                {studentName(students, row.student_id)} was not saved —{" "}
                {skippedReasonText(row.reason)}.
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {total > 0 ? (
        <div>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!editable || saving || entries.length === 0}
            onClick={onSave}
            title={lock ?? undefined}
            style={{ minHeight: 44, minWidth: 160 }}
          >
            {saving ? "Saving…" : "Save register"}
          </button>{" "}
          {editable && entries.length === 0 ? (
            <span className="muted">
              Tap at least one child's status to save.
            </span>
          ) : null}
        </div>
      ) : null}

      <ClassUpdate data={data} />
    </div>
  );
}

export function Register() {
  const [selectedDate, setSelectedDate] = useState<string | undefined>(undefined);
  const [nonce, setNonce] = useState(0);
  const [data, setData] = useState<RegisterResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [drafts, setDrafts] = useState<RegisterDrafts>({});
  const [touched, setTouched] = useState<ReadonlySet<number>>(new Set());
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [skipped, setSkipped] = useState<
    Array<{ student_id: number; reason: string }>
  >([]);
  const [extraDiscrepancies, setExtraDiscrepancies] = useState<
    RegisterDiscrepancy[]
  >([]);

  useEffect(() => {
    let live = true;
    setLoading(true);
    setLoadError(null);
    api
      .getRegister(selectedDate)
      .then((response) => {
        if (!live) return;
        setData(response);
        setDrafts(draftFromStudents(response.students ?? []));
        setTouched(new Set());
        setLoading(false);
      })
      .catch((error: unknown) => {
        if (!live) return;
        setLoadError(error);
        setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [selectedDate, nonce]);

  function handleCycle(studentId: number) {
    if (!data?.editable || saving) return;
    const student = (data.students ?? []).find(
      (row) => row.student_id === studentId,
    );
    setDrafts((previous) => {
      const current = studentId in previous
        ? previous[studentId]
        : student?.status ?? null;
      return { ...previous, [studentId]: nextRegisterStatus(current) };
    });
    setTouched((previous) => new Set(previous).add(studentId));
    setSavedMessage(null);
  }

  function handleDateChange(date: string) {
    setSelectedDate(date || undefined);
    setSkipped([]);
    setExtraDiscrepancies([]);
    setSavedMessage(null);
    setSaveError(null);
  }

  async function handleSave() {
    if (!data || saving || !data.editable) return;
    const entries = buildRegisterEntries(data.students ?? [], drafts, touched);
    if (entries.length === 0) return;
    setSaving(true);
    setSaveError(null);
    setSavedMessage(null);
    try {
      const response = await api.saveRegister(data.date, entries);
      setSavedMessage(
        `Saved ${response.saved_count} ${response.saved_count === 1 ? "mark" : "marks"}.`,
      );
      setSkipped(response.skipped ?? []);
      setExtraDiscrepancies(response.discrepancies ?? []);
      setNonce((value) => value + 1);
    } catch (caught) {
      setSaveError(
        caught instanceof Error
          ? caught.message
          : "The register could not be saved. Try again, or ask the front office.",
      );
    } finally {
      setSaving(false);
    }
  }

  if (!data) {
    return (
      <div className="page">
        <PageHeader title="Morning register" />
        {loading ? <Loading label="Loading today's register…" /> : null}
        {loadError ? (
          <ErrorState
            error={loadError}
            onRetry={() => setNonce((value) => value + 1)}
          />
        ) : null}
      </div>
    );
  }

  return (
    <RegisterView
      data={data}
      drafts={drafts}
      touched={touched}
      saving={saving}
      saveError={saveError}
      savedMessage={savedMessage}
      skipped={skipped}
      extraDiscrepancies={extraDiscrepancies}
      onCycle={handleCycle}
      onSave={() => void handleSave()}
      onDateChange={handleDateChange}
    />
  );
}
