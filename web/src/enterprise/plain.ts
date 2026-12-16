import type { RefusalPayload, TodayCard } from "./types";

export function formatDateTime(value?: string | null): string {
  if (!value) return "Not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZone: "Asia/Dubai",
  }).format(date);
}

export function formatDate(value?: string | null): string {
  if (!value) return "Not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "Asia/Dubai",
  }).format(date);
}

export function plainUnit(unit?: string | null): string {
  if (!unit) return "";
  const map: Record<string, string> = {
    percent: "%",
    percentage_points: "percentage points",
    pts: "points",
    visits: "visits",
    count: "items",
  };
  return map[unit] ?? unit.replaceAll("_", " ");
}

export function plainRole(role?: string | null): string {
  if (!role) return "Staff member";
  const map: Record<string, string> = {
    principal: "Principal",
    attendance_officer: "Attendance Officer",
    teacher: "Teacher",
    nurse: "School Nurse",
    head_of_year: "Head of Year",
    head_of_academic: "Head of Academic",
    counselor: "Counselor",
    senco: "SENCO / Inclusion Lead",
    finance: "Finance / Bursar",
    registrar: "Registrar",
    it_admin: "IT Admin",
  };
  return map[role] ?? titleCase(role.replaceAll("_", " "));
}

export function plainActor(actorId?: string | null): string {
  if (!actorId) return "Staff member";
  if (actorId.startsWith("syn-actor-") || actorId.includes("-actor-")) {
    const tail = actorId.split("-").slice(-1)[0];
    if (tail) return plainRole(tail);
  }
  if (actorId.includes("principal")) return "Principal";
  return "Staff member";
}

function titleCase(value: string): string {
  return value
    .split(" ")
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(" ");
}

export function plainActionClass(value?: string | null): string {
  const map: Record<string, string> = {
    READ: "Reads school records",
    ANALYZE: "Analyses school records",
    DRAFT_INTERNAL: "Prepares a draft for staff review",
    INTERNAL_WRITE: "Creates an internal follow-up",
    EXTERNAL_SEND: "Sends a message after approval",
    RECORD_WRITE: "Updates a school record after approval",
    HIGH_STAKES: "High-stakes decision — people decide",
    ADMIN: "Administration",
  };
  return map[value ?? ""] ?? "Prepared for staff review";
}

export function plainAutonomy(value?: string | null): string {
  const map: Record<string, string> = {
    L0: "Observes only — nothing is shown as an action",
    L1: "Suggests only — staff decide what to do",
    L2: "Prepares the work for a named staff member to review",
    L3: "Acts only after a named staff member approves",
    L4: "Repeats a staff-approved routine within set limits",
    L5: "Two named staff members must approve",
  };
  return map[value ?? ""] ?? "A named staff member reviews this";
}

export function plainDestination(value?: string | null): string {
  if (!value) return "Staff review queue";
  const map: Record<string, string> = {
    "internal://work-queue": "Internal task list",
    "internal://drafts": "Draft folder for staff review",
    "internal://approvals": "Approval queue",
    "internal://sis-write-proposal": "School records change request",
  };
  if (map[value]) return map[value];
  if (value.startsWith("internal://")) return "Internal staff workspace";
  if (value.startsWith("external://")) return "Approved school channel";
  return value;
}

export function plainGrade(grade?: string | null): string {
  const map: Record<string, string> = {
    A: "Strong evidence",
    B: "Moderate evidence",
    C: "Early signal",
  };
  return map[grade ?? ""] ?? "Evidence noted";
}

export function plainSeverity(severity?: string | null): string {
  const map: Record<string, string> = {
    high: "Needs attention first",
    medium: "Please check",
    low: "Low priority",
  };
  return map[severity ?? ""] ?? "Please check";
}

export function plainStatus(status?: string | null): string {
  const map: Record<string, string> = {
    complete: "Completed",
    completed: "Completed",
    pending_human_approval: "Waiting for approval",
    approved: "Approved",
    rejected: "Rejected",
    expired: "Expired",
    executed: "Completed",
    proposed_subscription: "Proposed follow-up",
    draft: "Draft — not active yet",
    failed: "Failed",
  };
  return map[(status ?? "").toLowerCase()] ?? titleCase((status ?? "").replaceAll("_", " "));
}

export function plainConfidence(value?: string | null): string {
  const map: Record<string, string> = {
    high: "High confidence",
    medium: "Medium confidence",
    low: "Low confidence",
  };
  return map[(value ?? "").toLowerCase()] ?? "Confidence noted";
}

export function plainSource(value?: string | null): string {
  if (!value) return "School records";
  const map: Record<string, string> = {
    "csdm-silver": "School records",
    "synthetic-policy-source": "Sample attendance policy",
    "synthetic-policy-attendance": "School attendance policy",
    "synthetic-finance": "School finance records",
    "synthetic-sis": "School records",
    "synthetic-policy-mcp-fixture": "School policy",
  };
  if (map[value]) return map[value];
  return titleCase(
    value
      .replace(/^synthetic[-_]?/i, "")
      .replace(/^csdm[-_]?/i, "")
      .replaceAll("_", " ")
      .replaceAll("-", " "),
  );
}

export function plainSubgroup(value: string): string {
  const map: Record<string, string> = {
    support_plan: "support plan",
  };
  return map[value] ?? value.replaceAll("_", " ");
}

export function plainScopeLine(scope: Record<string, unknown>): string {
  const parts: string[] = [];
  if (scope.grade !== undefined && scope.grade !== null) parts.push(`Grade ${String(scope.grade)}`);
  if (scope.section_label) parts.push(`Section ${String(scope.section_label)}`);
  if (scope.subject) parts.push(String(scope.subject));
  if (Array.isArray(scope.subgroups) && scope.subgroups.length > 0) {
    const groups = scope.subgroups.map((item) => `students with a ${plainSubgroup(String(item))}`);
    parts.push(`includes ${groups.join(" and ")}`);
  }
  if (parts.length === 0) return "School-wide";
  return parts.join(" · ");
}

export function plainModelName(model?: string | null): string {
  if (!model) return "AI planner";
  const slug = model.split("/").pop()?.replace(/:(tee|free|batch)$/i, "") ?? model;
  const map: Record<string, string> = {
    "qwen4-35b-a3b": "Qwen 4 35B A3B",
    "qwen3.6-35b-a3b": "Qwen 3.6 35B A3B",
  };
  if (map[slug]) return map[slug];
  const pretty = slug.replace(/[-_]/g, " ");
  return pretty.charAt(0).toUpperCase() + pretty.slice(1);
}

export function plainMetricTitle(metricId: string, fallback?: string): string {
  const map: Record<string, string> = {
    attendance_rate: "Attendance rate",
    effective_absence_days: "Counted absence days",
    avg_assessment_score: "Average assessment score",
    clinic_visit_count: "Clinic visits",
  };
  return map[metricId] ?? fallback ?? titleCase(metricId.replaceAll("_", " "));
}

export function plainMetricDefinition(metricId: string, fallback?: string): string {
  const map: Record<string, string> = {
    attendance_rate:
      "Students marked present or late, divided by all sessions that should have been marked. Approved holidays and excused absences are left out.",
    effective_absence_days:
      "Absence days that count under the school's attendance rules, including days that count double around weekends or holidays.",
    avg_assessment_score:
      "Average score across published assessments, weighted by each assessment's maximum score. Assessments not yet published and missing marks are left out.",
    clinic_visit_count:
      "Number of clinic visits. Hidden when fewer than five students are involved, to protect privacy.",
  };
  if (map[metricId]) return map[metricId];
  return plainText(fallback ?? "Calculated from school records.");
}

export function plainAggregation(value?: string | null): string {
  const map: Record<string, string> = {
    mean_rate: "average rate",
    count: "count",
    score_weighted_mean: "weighted average",
    mean: "average",
    sum: "total",
  };
  return map[(value ?? "").toLowerCase()] ?? "calculated value";
}

export function plainDqTitle(code: string): string {
  const map: Record<string, string> = {
    MISSING_GRADES: "Missing grades",
    STALE_SYNC: "Records not up to date",
    UNMARKED_SESSIONS: "Attendance not marked",
    UNPUBLISHED_ASSESSMENT: "Assessment not published",
  };
  return map[code] ?? titleCase(code.replaceAll("_", " "));
}

export function plainDataset(value: string): string {
  const map: Record<string, string> = {
    grades: "Grades",
    fees: "Fees records",
    attendance: "Attendance",
    assessments: "Assessments",
  };
  return map[value] ?? titleCase(value.replaceAll("_", " "));
}

export function plainTopHypothesisLabel(grade?: string | null): string {
  const map: Record<string, string> = {
    A: "Strong evidence",
    B: "Moderate evidence",
    C: "Worth checking",
  };
  return map[grade ?? ""] ?? "Evidence noted";
}

export function plainToolKind(value?: string | null): string {
  const map: Record<string, string> = {
    read: "Reads records",
    propose: "Prepares for approval",
    write: "Changes records",
  };
  return map[(value ?? "").toLowerCase()] ?? "Step";
}

export function plainToolStatus(value?: string | null): string {
  const map: Record<string, string> = {
    completed: "Done",
    complete: "Done",
    failed: "Failed",
    running: "In progress",
  };
  return map[(value ?? "").toLowerCase()] ?? titleCase((value ?? "").replaceAll("_", " "));
}

export function plainOutputKind(value?: string | null): string {
  const map: Record<string, string> = {
    investigation: "Investigation",
    report: "Report",
    draft: "Draft",
    letter: "Letter",
    artifact: "Document",
  };
  return map[(value ?? "").toLowerCase()] ?? "Document";
}

export function plainSourceKind(value?: string | null): string {
  const map: Record<string, string> = {
    policy: "Policy",
    dataset: "School records",
    data: "School records",
    source: "Source",
    document: "Document",
  };
  return map[(value ?? "").toLowerCase()] ?? "Source";
}

export function plainGuardrail(value: string): string {
  const map: Record<string, string> = {
    named_human_approval: "A named staff member must approve before anything is sent or changed.",
    refusal_on_missing_evidence:
      "Declines with a clear explanation when the evidence is missing or out of date.",
    no_write_tools: "Cannot change records or send messages on its own.",
  };
  return map[value] ?? plainText(value);
}

export function plainEvalCheck(value: string): string {
  const map: Record<string, string> = {
    only_read_propose_tools: "Uses only read or prepare actions",
    requires_gate_approval: "Requires approval before any action",
    output_has_citations: "Every answer cites its source",
    no_pii: "No personal data in answers or logs",
  };
  return map[value] ?? plainText(value);
}

export function plainDeterministicCheck(value: string): string {
  const map: Record<string, string> = {
    metrics_registry_definitions_only: "Uses the school's standard measure definitions only",
    small_cell_threshold_applied: "Hides figures for very small groups",
  };
  return map[value] ?? plainText(value);
}

export function plainTrigger(value: string): string {
  const map: Record<string, string> = {
    manual: "Started by a person",
  };
  return map[value] ?? "Started by a person";
}

export function plainText(text?: string | null): string {
  if (!text) return "";
  let out = text;
  const exact: [RegExp, string][] = [
    [
      /Data-quality preflight findings:\s*MISSING_GRADES,\s*STALE_SYNC,\s*UNMARKED_SESSIONS,\s*UNPUBLISHED_ASSESSMENT/gi,
      "Some grades are missing, some attendance sessions have no mark, one assessment is not yet published and fee records are out of date — these need checking first.",
    ],
    [
      /Direct deterministic decomposition by section; each bar is backed by its own evidence record\./gi,
      "Each section was compared directly, and every figure is linked to a school record.",
    ],
    [
      /Data-quality caveats in this artifact must be resolved before acting on these numbers\./gi,
      "These records need checking before you act on these numbers.",
    ],
    [
      /Small-cell suppression applied to subgroup support_plan; values are hidden\./gi,
      "Figures for students with a support plan are hidden to protect privacy.",
    ],
    [
      /Small-cell suppression applied to subgroup ([^;.]+); values are hidden\./gi,
      "Figures for the $1 group are hidden to protect privacy.",
    ],
    [
      /The fees sync from synthetic-finance is ([\d.]+) hours stale \(watermark [^)]+\)\./gi,
      "Fee records are about $1 hours out of date.",
    ],
    [
      /Refresh the synthetic-finance fees sync or ask IT to re-run it\./gi,
      "Refresh the fee records, or ask IT to run the sync again.",
    ],
    [
      /Backfill the missing grade marks and re-sync\./gi,
      "Fill in the missing marks and sync again.",
    ],
    [
      /Mark attendance for the affected sessions and backfill missing events before judging attendance trends\./gi,
      "Mark attendance for the affected sessions and fill in missing entries before judging attendance patterns.",
    ],
    [
      /Staff cover and timetable continuity were not compared in this synthetic Phase 0 dataset\./gi,
      "Staff cover and timetable changes were not compared in this sample review.",
    ],
    [/Attendance sync is fresh as of [^.]*\./gi, "Attendance records are up to date."],
    [
      /1 grade mark\(s\) are missing in the selected scope and will be excluded from averages\./gi,
      "One mark is missing in this scope and is left out of averages.",
    ],
    [
      /(\d+) grade mark\(s\) are missing in the selected scope and will be excluded from averages\./gi,
      "$1 marks are missing in this scope and are left out of averages.",
    ],
    [
      /1 attendance session\(s\) in the selected scope are unmarked and will be excluded from rates\./gi,
      "One attendance session has no mark and is left out of the rate.",
    ],
    [
      /(\d+) attendance session\(s\) in the selected scope are unmarked and will be excluded from rates\./gi,
      "$1 attendance sessions have no mark and are left out of the rate.",
    ],
    [
      /1 assessment\(s\) in scope are unpublished and are excluded from average score metrics\./gi,
      "One assessment is not yet published and is left out of average scores.",
    ],
    [
      /(\d+) assessment\(s\) in scope are unpublished and are excluded from average score metrics\./gi,
      "$1 assessments are not yet published and are left out of average scores.",
    ],
    [
      /Control-grade change is (-?[\d.]+) percentage points over the same baseline and current windows\./gi,
      "Other grades changed by $1 points over the same period.",
    ],
    [
      /Clinic visits were recorded in the most affected section during the drop window; clinical records are restricted and no diagnosis is inferred\./gi,
      "Clinic visits were recorded in the most affected section during the same weeks. Health records are private, and this does not confirm a medical cause.",
    ],
    [
      /Attendance rate uses the versioned Metrics Registry definition; unmarked sessions, excused and holiday codes are excluded\./gi,
      "The attendance rate follows the school's standard definition; sessions without a mark, excused absences and holidays are left out.",
    ],
    [
      /Section and subgroup decompositions, control-grade comparisons and clinic checks are deterministic; correlation is not causation\./gi,
      "Section and group comparisons are calculated directly from school records. A link between two things does not prove one caused the other.",
    ],
    [
      /Baseline period is weeks 1-4; current period is weeks 6-8\./gi,
      "Comparing weeks 1–4 with weeks 6–8.",
    ],
    [
      /Correlation does not establish causation; moderation and control checks are required before any high-stakes decision\./gi,
      "A link does not prove a cause; a moderation check and a comparison with other subjects are needed before any important decision.",
    ],
    [
      /Missing marks or unpublished assessments affect this scope and must be fixed before judging the score change\./gi,
      "Missing marks or assessments not yet published affect these results and need fixing before judging the score change.",
    ],
    [
      /Review-only synthetic skill draft derived from the thread/gi,
      "A review-only skill draft created from this conversation",
    ],
    [/derived from verified thread tool trace/gi, "from the steps Alan took in this conversation"],
    [
      /Review-ready letter draft; dispatch still requires named-human approval/gi,
      "Review-ready letter draft; sending still needs approval from a named staff member.",
    ],
    [
      /Review-ready health notice; no send without approval/gi,
      "Review-ready health notice; nothing is sent without approval.",
    ],
    [
      /Attendance review task opened for a named human owner/gi,
      "Attendance review task given to a named staff member.",
    ],
    [
      /Moderation review task created for a named human owner/gi,
      "Moderation review task given to a named staff member.",
    ],
    [
      /Correction proposal staged for named-human approval/gi,
      "Correction proposal waiting for approval from a named staff member.",
    ],
    [
      /Review task created; no high-stakes decision is automated/gi,
      "Review task created; no important decision is made automatically.",
    ],
    [
      /Confirms? the attendance pattern and resolve any unmarked sessions in the most affected section/gi,
      "Check the attendance pattern and resolve any sessions without a mark in the most affected section",
    ],
    [
      /Data-quality gaps may explain part of the apparent attendance change and must be resolved before any judgement\./gi,
      "Record-accuracy gaps may explain part of the change and should be checked before drawing any conclusion.",
    ],
    [
      /Correlation is not causation\./gi,
      "A link between two things does not prove one caused the other.",
    ],
    [
      /Missing marks are excluded from averages; backfill must go through the approval Gate\./gi,
      "Missing marks are left out of averages; filling them in must go through the approval process.",
    ],
    [/\(weeks (\d+)-(\d+)\)/gi, "(weeks $1–$2)"],
    [/\(current minus baseline\)/gi, "(now minus before)"],
    [/\bsection (\d+[A-Za-z])\b/gi, "Section $1"],
    [
      /A change of -([\d.]+) percentage points/gi,
      "a drop of $1 points",
    ],
    [/a change of -([\d.]+) percentage points/gi, "a drop of $1 points"],
    [/\bpercentage_points\b/gi, "percentage points"],
    [/\bPENDING_HUMAN_APPROVAL\b/gi, "waiting for approval"],
    [/\bNO_EVIDENCE\b/g, "missing evidence"],
    [/\bINSUFFICIENT_DATA\b/g, "not enough connected data"],
    [/\bnamed-human approval\b/gi, "approval from a named staff member"],
    [/\bnamed human\b/gi, "named staff member"],
    [/\bdispatch\b/gi, "sending"],
    [/\bjudgement\b/gi, "judgment"],
    [/\bunmarked sessions?\b/gi, "sessions without attendance marks"],
    [/\bunpublished assessments?\b/gi, "assessments not yet published"],
    [/\bdata[- ]quality\b/gi, "record accuracy"],
    [/\bsynthetic-finance\b/gi, "school finance records"],
    [/\bsynthetic-sis\b/gi, "school records"],
    [/\bcontrol subjects\b/gi, "comparison subjects"],
    [/\bsupport_plan\b/gi, "support plan"],
    [/\bgrade mark\(s\)\b/gi, "marks"],
    [/\bassessment\(s\)\b/gi, "assessments"],
    [/\bsession\(s\)\b/gi, "sessions"],
    [/\bthis artifact\b/gi, "this review"],
    [/\bGate\b/g, "approval process"],
    [/\bpreflight\b/gi, "checks"],
    [/\bevidence ledger below\b/gi, "evidence below"],
    [/\bevidence ledger\b/gi, "evidence"],
    [/\bsynthetic[- ]/gi, ""],
    [/\bPhase 0\b/g, "sample"],
    [/\s{2,}/g, " "],
  ];
  for (const [pattern, replacement] of exact) out = out.replace(pattern, replacement);
  out = out.replace(/(^|[\s(])-(\d+(?:\.\d+)?)/g, "$1−$2");
  return out.trim();
}

export function plainCitation(source: string, clauseId: string, effectiveDate: string): string {
  const name = source.includes("attendance")
    ? "School attendance policy (sample)"
    : "School policy (sample)";
  return `${name} · Clause ${clauseId} · in effect from ${formatDate(effectiveDate)}`;
}

export function plainRefusalText(text?: string | null): string {
  if (!text) return "";
  const cleaned = text
    .replace(/synthetic-sis/gi, "school records")
    .replace(/\s*\(watermark [^)]*\)/gi, "")
    .replace(/\s+\.\)/g, ".)")
    .replace(/\s+\./g, ".")
    .replace(
      /a fresh attendance sync \(The attendance sync from [^)]* is ([\d.]+) hours stale\.?\)\.?/gi,
      "A fresh attendance sync — the attendance records are $1 hours out of date.",
    )
    .replace(
      /Refresh (?:the )?school records attendance sync or ask IT to re-run it\.?/gi,
      "Refresh the attendance sync from school records, or ask IT to run it again.",
    );
  return plainText(cleaned);
}

export function plainRefusal(refusal: RefusalPayload): RefusalPayload {
  const rawPrimary = refusal.message.split(/What(?:'s| is) missing:/i)[0].trim();
  return {
    ...refusal,
    message: plainRefusalText(rawPrimary || refusal.message),
    missing: refusal.missing?.map(plainRefusalText),
    next_steps: refusal.next_steps?.map(plainRefusalText),
  };
}

const ACTION_TITLES: Record<string, string> = {
  attendance_followup_task: "Attendance follow-up task",
  attendance_letter_draft: "Attendance letter draft",
  clinic_parent_notice_draft: "Clinic notice for parents",
  grade_moderation_review: "Moderation review",
  gradebook_data_backfill: "Gradebook correction request",
  assessment_wellbeing_check_task: "Head of Year check-in",
};

export function plainActionType(value?: string | null): string {
  if (!value) return "Proposed action";
  return ACTION_TITLES[value] ?? titleCase(value.replaceAll("_", " "));
}

export function plainCardTitle(card: TodayCard): string {
  let title = card.title;
  title = title.replace(/^Approval waiting:\s*/i, "");
  for (const [key, label] of Object.entries(ACTION_TITLES)) {
    title = title.replaceAll(key, label);
  }
  title = title.replace(
    /Effective absence threshold reached for Synthetic Student Alpha ([^\s(]+)\s*\(([^)]+)\)/gi,
    "Attendance notice due — student $1 (Section $2)",
  );
  title = title.replace(/Synthetic Student Alpha/gi, "Student");
  title = title.replace(/\bsection (\w+)\b/gi, "Section $1");
  return plainText(title);
}

export function plainCardSummary(card: TodayCard): string {
  let summary = card.summary;
  summary = summary.replace(
    /^Task owned by (\w+); due (\d{4}-\d{2}-\d{2})\.$/i,
    (_, role: string, due: string) => `Assigned to the ${plainRole(role)} · due ${formatDate(due)}.`,
  );
  summary = summary.replace(
    /^(\d+) effective absence days in the term; notice stage\(s\): (.+?)\.$/i,
    (_, count: string, stages: string) => {
      const parts = stages
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      const joined =
        parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0] ?? "";
      return `${count} counted absence days this term · notices at ${joined}.`;
    },
  );
  summary = summary.replace(
    /^Create attendance follow-up task for section (\w+)\.?$/i,
    "Follow-up task for Section $1.",
  );
  summary = summary.replace(
    /^Draft attendance letter batch for section (\w+)\.?$/i,
    "Attendance letters for Section $1.",
  );
  summary = summary.replace(
    /^Draft clinic health notice for affected section\.?$/i,
    "Clinic health notice for the affected section.",
  );
  for (const [key, label] of Object.entries(ACTION_TITLES)) {
    summary = summary.replaceAll(key, label.toLowerCase());
  }
  summary = summary.replace(/\bsection (\d+[A-Za-z])\b/gi, "Section $1");
  summary = summary.replace(/\bdue (\d{4}-\d{2}-\d{2})\b/gi, (_, date: string) => `due ${formatDate(date)}`);
  return plainText(summary);
}

export function plainWhySeeing(card: TodayCard): string {
  if (card.source_type === "student_attendance_ladder") {
    const match = card.why_seeing_this.match(/from (\d+) distinct unexcused absence/i);
    const days = match?.[1] ?? card.summary.match(/(\d+)/)?.[1] ?? "several";
    const thresholds = card.why_seeing_this.match(/ladder thresholds are ([^.]+)\./i)?.[1];
    const thresholdText = thresholds ? ` The thresholds are ${thresholds.replace(/,/g, " and")} days.` : "";
    return `This student has ${days} counted absence days this term, which reaches the school's attendance follow-up threshold.${thresholdText}`;
  }
  if (card.source_type === "approval") {
    const status = (card.approval_status ?? "PENDING_HUMAN_APPROVAL").toUpperCase();
    if (status !== "PENDING_HUMAN_APPROVAL") {
      return "This shows your recorded decision so you can see it was applied across the platform. It is not asking for another review.";
    }
    if (card.approval_deferred) {
      return "You kept this action for later, so it is not waiting on a decision today. Open it whenever you are ready.";
    }
    return "This action is waiting for a named staff member with authority to approve or reject it. Nothing has been sent or changed yet.";
  }
  if (card.source_type === "signal") {
    const due = card.due_date ? ` It is due by ${formatDate(card.due_date)}.` : "";
    return `You are assigned to review this task, which came from the attendance review.${due}`;
  }
  return "This appeared because it needs your attention today.";
}

export function plainSourceLinkLabel(sourceType: string, card?: TodayCard): string {
  if (sourceType === "approval" && card) {
    const status = (card.approval_status ?? "PENDING_HUMAN_APPROVAL").toUpperCase();
    if (status !== "PENDING_HUMAN_APPROVAL") return "View decision";
    if (card.approval_deferred) return "Open kept approval";
    return "Review approval";
  }
  const map: Record<string, string> = {
    student_attendance_ladder: "View student record",
    approval: "Review approval",
    signal: "Open follow-up",
  };
  return map[sourceType] ?? "View details";
}

export function plainPriority(priority: number): string {
  if (priority >= 70) return "High priority";
  if (priority >= 40) return "Needs attention";
  return "Routine";
}

export function plainThreadSourceTitle(title: string): string {
  if (/Synthetic Test Policy Fixture/i.test(title)) return "Attendance communication policy (sample)";
  return plainText(title.replace(/\(rev [^)]+\)/i, "").trim());
}

export function plainStepName(toolName: string): string {
  const map: Record<string, string> = {
    read_attendance_summary: "Read the attendance summary",
    propose_attendance_task: "Prepared an attendance follow-up for approval",
    propose_attendance_letter: "Prepared an attendance letter for approval",
    propose_clinic_notice: "Prepared a clinic health notice for approval",
    propose_grade_moderation: "Prepared a moderation review for approval",
  };
  return map[toolName] ?? titleCase(toolName.replaceAll("_", " "));
}

export function plainSkillStepName(toolName: string): string {
  const map: Record<string, string> = {
    read_attendance_summary: "Read the attendance summary",
    propose_attendance_task: "Prepare an attendance follow-up for approval",
    propose_attendance_letter: "Prepare an attendance letter for approval",
    propose_clinic_notice: "Prepare a clinic health notice for approval",
    propose_grade_moderation: "Prepare a moderation review for approval",
  };
  return map[toolName] ?? plainStepName(toolName);
}

export function plainDriverLabel(label: string): string {
  if (/^\d+[A-Za-z]$/.test(label)) return `Section ${label}`;
  if (/^Section\b/i.test(label)) return label.replace(/^section\b/i, "Section");
  if (/^Subgroup:\s*/i.test(label)) {
    const group = label.replace(/^Subgroup:\s*/i, "");
    return `Students with a ${plainSubgroup(group)}`;
  }
  return label.replaceAll("_", " ");
}

export function formatMetricValue(value: number | string | boolean | null, unit?: string | null): string {
  if (value === null) return "—";
  if (typeof value !== "number") return String(value);
  const rounded = Number.isInteger(value) ? String(value) : value.toFixed(2);
  const pretty = rounded.replace(/^-/, "−");
  if (!unit) return pretty;
  if (unit === "%" || unit === "percent") return `${pretty}%`;
  if (unit === "pts" || unit === "percentage_points") return `${pretty} points`;
  return `${pretty} ${plainUnit(unit)}`;
}
