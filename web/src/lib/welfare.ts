// Pure helpers for the Day 5 case cards (welfare convergence + data health).
//
// The cards render what the API computed: a case without a resolved clause is
// shown as uncited, not hidden; a blocker is named with its closed reason code;
// a malformed row is dropped rather than rendered with a guessed number.
// English is the default; Arabic copy comes from `lib/branding.ts`.

import { translate, type Locale } from "./branding";

export interface WelfareSignals {
  clinic_visits?: number;
  clinic_last_visit?: string | null;
  absent_days?: number;
  late_count?: number;
  friday_or_holiday?: boolean;
  grade_delta_pct?: number;
  grade_course?: string;
  grade_assessment?: string;
  sen_tier?: number | null;
}

export interface WelfarePolicy {
  clause_id?: string;
  clause_number?: string;
  policy_title?: string;
  policy_reference?: string;
  source_file?: string;
  heading?: string;
  policy_pack_version?: string | null;
  risk_type?: string;
}

export interface WelfareDraft {
  subject?: string;
  body?: string;
  tone?: string;
}

export interface WelfareCase {
  case_ref: string;
  student_id: number;
  student_name?: string;
  grade_level: number;
  status: string;
  signals: WelfareSignals;
  policy: WelfarePolicy | null;
  recommended_action?: string;
  truancy_suppressed: boolean;
  family_draft?: WelfareDraft | null;
  reason?: string;
  as_of?: string;
}

export interface WelfareScan {
  status: string;
  school_id: string;
  generated_at: string;
  window: { since: string; until: string; days: number };
  thresholds: { clinic_visits: number; grade_delta_pct: number; window_days: number };
  policy_pack_version?: string | null;
  count: number;
  suppressed_count: number;
  cases: WelfareCase[];
}

export interface HealthSection {
  grade_level: number;
  active: number;
  present: number;
  marked: number;
  completeness_pct: number;
  status: string;
  reason_code?: string | null;
}

export interface HealthBlocker {
  reason_code: string;
  scope: string;
  grade_level?: number;
  detail: string;
}

export interface DataHealth {
  status: string;
  school_id: string;
  date: string;
  generated_at: string;
  register_pct: number;
  sections: HealthSection[];
  sis: {
    status: string;
    connector?: string;
    last_success_at?: string | null;
    age_hours?: number | null;
    max_age_hours?: number;
  };
  blockers: HealthBlocker[];
}

export const WELFARE_EMPTY =
  "No converging case in the window. Clinic visits, absences and grade movement did not meet all three thresholds.";

export const WELFARE_UNCITED =
  "Not cited: no safeguarding clause resolved, so the attendance notice stands.";

export const WELFARE_CANCELLED = "Truancy notice cancelled";

export const HEALTH_OK = "Every register in scope is complete enough to send from.";

export function welfareCases(scan: WelfareScan | null | undefined): WelfareCase[] {
  const raw = Array.isArray(scan?.cases) ? scan.cases : [];
  return raw.filter((item): item is WelfareCase => {
    if (!item || typeof item !== "object") return false;
    if (typeof item.case_ref !== "string" || !item.case_ref) return false;
    if (typeof item.student_id !== "number") return false;
    if (typeof item.grade_level !== "number") return false;
    return !!item.signals && typeof item.signals === "object";
  });
}

export function isCited(item: WelfareCase): boolean {
  return item.status === "OK" && !!item.policy?.clause_id
    && item.truancy_suppressed === true;
}

export function welfareSignalText(
  signals: WelfareSignals,
  locale: Locale = "en",
): string {
  const arabic = locale === "ar";
  const parts: string[] = [];
  if (typeof signals.clinic_visits === "number") {
    parts.push(
      arabic
        ? translate("ar", "welfareClinicVisits", { count: signals.clinic_visits })
        : `${signals.clinic_visits} clinic visit${signals.clinic_visits === 1 ? "" : "s"}`,
    );
  }
  if (typeof signals.absent_days === "number") {
    parts.push(
      arabic
        ? translate("ar", "welfareAbsentDays", { count: signals.absent_days })
        : `${signals.absent_days} absent day${signals.absent_days === 1 ? "" : "s"}`,
    );
  }
  if (signals.friday_or_holiday) {
    parts.push(arabic ? translate("ar", "welfareFriday") : "Friday or holiday-adjacent");
  }
  if (typeof signals.grade_delta_pct === "number") {
    parts.push(
      arabic
        ? translate("ar", "welfarePoints", { count: signals.grade_delta_pct })
        : `${signals.grade_delta_pct} points vs the recorded mean`,
    );
  }
  if (typeof signals.sen_tier === "number") {
    parts.push(
      arabic
        ? translate("ar", "welfareSenTier", { count: signals.sen_tier })
        : `SEN tier ${signals.sen_tier}`,
    );
  }
  return parts.join(" · ");
}

export function welfareClauseText(
  policy: WelfarePolicy | null,
  locale: Locale = "en",
): string {
  if (!policy) return "";
  const number = policy.clause_number ?? policy.clause_id ?? (locale === "ar" ? "—" : "clause");
  if (locale === "ar") {
    return policy.policy_title
      ? translate("ar", "welfareClauseTitle", {
          clause: number,
          title: policy.policy_title,
        })
      : translate("ar", "welfareClause", { clause: number });
  }
  return `Clause ${number}${policy.policy_title ? ` · ${policy.policy_title}` : ""}`;
}

export function welfareSummary(
  scan: WelfareScan | null | undefined,
  locale: Locale = "en",
): string {
  if (!scan) return "";
  const count = welfareCases(scan).length;
  if (count === 0) {
    return locale === "ar" ? translate("ar", "welfareEmpty") : WELFARE_EMPTY;
  }
  const suppressed = typeof scan.suppressed_count === "number"
    ? scan.suppressed_count
    : 0;
  if (locale === "ar") {
    return translate("ar", "welfareSummary", { count, suppressed });
  }
  return `${count} case${count === 1 ? "" : "s"} in the last ${scan.window?.days ?? 14} days · ${suppressed} punitive notice${suppressed === 1 ? "" : "s"} cancelled.`;
}

// ---------------------------------------------------------------------------
// Data health
// ---------------------------------------------------------------------------

export function healthBlockers(health: DataHealth | null | undefined): HealthBlocker[] {
  const raw = Array.isArray(health?.blockers) ? health.blockers : [];
  return raw.filter((item): item is HealthBlocker => {
    if (!item || typeof item !== "object") return false;
    return typeof item.reason_code === "string" && !!item.reason_code;
  });
}

export function healthSections(health: DataHealth | null | undefined): HealthSection[] {
  const raw = Array.isArray(health?.sections) ? health.sections : [];
  return raw.filter((item): item is HealthSection => {
    if (!item || typeof item !== "object") return false;
    return typeof item.grade_level === "number"
      && typeof item.completeness_pct === "number";
  });
}

export function healthSectionText(
  section: HealthSection,
  locale: Locale = "en",
): string {
  if (locale === "ar") {
    return translate("ar", "healthSection", {
      grade: section.grade_level,
      present: section.present,
      active: section.active,
      pct: section.completeness_pct,
    });
  }
  return `Grade ${section.grade_level} · ${section.present}/${section.active} present (${section.completeness_pct}%)`;
}

export function healthBlockerText(
  blocker: HealthBlocker,
  locale: Locale = "en",
): string {
  if (locale === "ar") {
    const scope =
      blocker.scope === "grade" && typeof blocker.grade_level === "number"
        ? translate("ar", "healthBlockerGrade", { grade: blocker.grade_level })
        : translate("ar", "healthBlockerSchool");
    return `${scope} · ${blocker.reason_code} · ${blocker.detail}`;
  }
  const scope = blocker.scope === "grade" && typeof blocker.grade_level === "number"
    ? `Grade ${blocker.grade_level}`
    : "School";
  return `${scope} · ${blocker.reason_code} · ${blocker.detail}`;
}

export function healthSummary(
  health: DataHealth | null | undefined,
  locale: Locale = "en",
): string {
  if (!health) return "";
  const blockers = healthBlockers(health);
  if (blockers.length === 0) {
    return locale === "ar" ? translate("ar", "healthOk") : HEALTH_OK;
  }
  const grades = blockers
    .filter((item) => item.scope === "grade" && typeof item.grade_level === "number")
    .map((item) => `Grade ${item.grade_level}`);
  const school = blockers.some((item) => item.scope !== "grade");
  if (locale === "ar") {
    const gradeText = blockers
      .filter((item) => item.scope === "grade" && typeof item.grade_level === "number")
      .map((item) => translate("ar", "healthBlockerGrade", { grade: item.grade_level ?? "" }))
      .join("، ");
    const parts: string[] = [];
    if (gradeText) parts.push(translate("ar", "healthSummaryBlocked", { grades: gradeText }));
    if (school) parts.push(translate("ar", "healthSummaryStale"));
    return `${parts.join(" · ")}. ${translate("ar", "healthSummaryTail")}`;
  }
  const parts: string[] = [];
  if (grades.length) parts.push(`${grades.join(", ")} blocked`);
  if (school) parts.push("the SIS sync is stale");
  return `${parts.join(" · ")}. Other grades still process.`;
}

export function sisText(
  health: DataHealth | null | undefined,
  locale: Locale = "en",
): string {
  const sis = health?.sis;
  if (!sis) return "";
  if (locale === "ar") {
    if (sis.status === "UNKNOWN") return translate("ar", "sisUnknown");
    if (sis.status === "STALE") {
      return translate("ar", "sisStale", {
        age: sis.age_hours ?? "—",
        max: sis.max_age_hours ?? "—",
      });
    }
    return translate("ar", "sisFresh", { age: sis.age_hours ?? "—" });
  }
  if (sis.status === "UNKNOWN") {
    return "SIS sync: no timestamp recorded (not treated as stale).";
  }
  if (sis.status === "STALE") {
    return `SIS sync: stale · last success ${sis.age_hours}h ago (ceiling ${sis.max_age_hours}h).`;
  }
  return `SIS sync: fresh · last success ${sis.age_hours}h ago.`;
}
