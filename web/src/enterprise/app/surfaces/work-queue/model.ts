import { resolveLocale } from "../../i18n";
import type {
  ApprovalItem,
  NotificationsResponse,
  OutboxRecord,
  QuietHoursState,
  TaskFilter,
  TaskLane,
  WorkItem,
} from "./types";

export type QueueTab = "tasks" | "handoffs" | "decisions";

export const QUEUE_TABS: readonly QueueTab[] = ["tasks", "handoffs", "decisions"] as const;

export const TASK_FILTERS: readonly TaskFilter[] = [
  "all",
  "open",
  "mine",
  "waiting",
  "blocked",
  "done",
] as const;

export function say(locale: string | null | undefined, en: string, ar: string): string {
  return resolveLocale(locale) === "ar" ? ar : en;
}

const ACTIVE_STATUSES = new Set([
  "OPEN",
  "IN_PROGRESS",
  "WAITING_APPROVAL",
  "BLOCKED",
]);
const CLOSED_STATUSES = new Set(["DONE", "CANCELLED"]);

export function isClosedStatus(status: string | null | undefined): boolean {
  return CLOSED_STATUSES.has(String(status ?? "").toUpperCase());
}

export function isActiveStatus(status: string | null | undefined): boolean {
  return ACTIVE_STATUSES.has(String(status ?? "").toUpperCase());
}

export function taskStatusLabel(status: string | null | undefined, locale?: string | null): string {
  const normalized = String(status ?? "").toUpperCase();
  const labels: Record<string, [string, string]> = {
    OPEN: ["Open", "مفتوحة"],
    IN_PROGRESS: ["In progress", "قيد التنفيذ"],
    WAITING_APPROVAL: ["Waiting for approval", "بانتظار الموافقة"],
    BLOCKED: ["Blocked", "متوقفة"],
    DONE: ["Completed", "مكتملة"],
    CANCELLED: ["Cancelled", "ملغاة"],
  };
  const pair = labels[normalized];
  if (pair) return say(locale, pair[0], pair[1]);
  return say(locale, "Needs review", "بحاجة إلى مراجعة");
}

export function taskFilterLabel(filter: TaskFilter, locale?: string | null): string {
  const labels: Record<TaskFilter, [string, string]> = {
    all: ["All tasks", "كل المهام"],
    open: ["Open", "المفتوحة"],
    mine: ["Assigned to me", "المسندة إليّ"],
    waiting: ["Waiting for approval", "بانتظار الموافقة"],
    blocked: ["Blocked", "المتوقفة"],
    done: ["Closed", "المغلقة"],
  };
  const pair = labels[filter];
  return say(locale, pair[0], pair[1]);
}

export function queueTabLabel(tab: QueueTab, locale?: string | null): string {
  const labels: Record<QueueTab, [string, string]> = {
    tasks: ["Tasks", "المهام"],
    handoffs: ["Handoffs", "التسليمات"],
    decisions: ["Decision log", "سجل القرارات"],
  };
  const pair = labels[tab];
  return say(locale, pair[0], pair[1]);
}

export function classifyTaskLane(item: WorkItem): TaskLane {
  const source = String(item.source ?? "").toLowerCase();
  const events = (item.decision_log ?? []).map((entry) => entry.event);
  if (item.status === "WAITING_APPROVAL" || item.requires_gate || item.approval_id) {
    return "waiting";
  }
  if (events.includes("handoff")) return "handoff";
  if (source.includes("routine") || source.includes("recurring")) return "routine";
  if (source.includes("alan") || source.includes("agent")) return "agent";
  return "human";
}

export function taskLaneLabel(lane: TaskLane, locale?: string | null): string {
  const labels: Record<TaskLane, [string, string]> = {
    agent: ["Alan task", "مهمة آلان"],
    human: ["Staff task", "مهمة موظف"],
    waiting: ["Waiting on approval", "بانتظار الموافقة"],
    handoff: ["Handed off", "تم تسليمها"],
    routine: ["Routine", "روتينية"],
  };
  const pair = labels[lane];
  return say(locale, pair[0], pair[1]);
}

export function filterTasks(
  items: readonly WorkItem[],
  filter: TaskFilter,
  actorId?: string | null,
): WorkItem[] {
  return items.filter((item) => {
    const status = String(item.status ?? "").toUpperCase();
    if (filter === "all") return true;
    if (filter === "open") return isActiveStatus(status);
    if (filter === "mine") return isActiveStatus(status) && !!actorId && item.owner_id === actorId;
    if (filter === "waiting") return status === "WAITING_APPROVAL";
    if (filter === "blocked") return status === "BLOCKED";
    if (filter === "done") return isClosedStatus(status);
    return true;
  });
}

export interface SlaInfo {
  status: "CLOSED" | "OVERDUE" | "ON_TRACK";
  overdue: boolean;
  escalation: string | null;
}

export function slaInfo(item: WorkItem, nowMs?: number): SlaInfo {
  const closed = isClosedStatus(item.status);
  if (closed) {
    return { status: "CLOSED", overdue: false, escalation: null };
  }
  let overdue: boolean;
  if (typeof item.overdue === "boolean") {
    overdue = item.overdue;
  } else if (item.sla_status === "OVERDUE") {
    overdue = true;
  } else if (item.sla_status === "ON_TRACK") {
    overdue = false;
  } else if (item.due_at) {
    const due = Date.parse(item.due_at);
    overdue = Number.isFinite(due) && typeof nowMs === "number" ? nowMs > due : false;
  } else {
    overdue = false;
  }
  const status: SlaInfo["status"] = overdue ? "OVERDUE" : "ON_TRACK";
  return {
    status,
    overdue,
    escalation: overdue ? item.sla_escalation ?? "OVERDUE_NEEDS_LEADERSHIP" : null,
  };
}

export function slaLabel(info: SlaInfo, locale?: string | null): string {
  if (info.status === "CLOSED") return say(locale, "Closed", "مغلقة");
  if (info.status === "OVERDUE") {
    return say(locale, "Overdue — needs leadership", "متأخرة — تحتاج إلى قيادة");
  }
  return say(locale, "On track", "في المسار الصحيح");
}

export type CompletionProofCode =
  | "CLOSED"
  | "NO_PROOF_REQUIRED"
  | "READY"
  | "APPROVAL_MISSING"
  | "WAITING_APPROVAL"
  | "APPROVAL_REJECTED"
  | "OUTBOX_PENDING"
  | "OUTBOX_RUNNING"
  | "OUTBOX_FAILED"
  | "OUTBOX_DEAD_LETTER";

export interface CompletionProof {
  required: boolean;
  canComplete: boolean;
  code: CompletionProofCode;
  approvalId: string | null;
  approvalStatus: string | null;
  outboxId: string | null;
  outboxStatus: string | null;
}

export function outboxForApproval(
  records: readonly OutboxRecord[] | null | undefined,
  approvalId: string | null | undefined,
): OutboxRecord | null {
  if (!records || !approvalId) return null;
  const matching = records.filter((record) => record.approval_id === approvalId);
  if (matching.length === 0) return null;
  const succeeded = matching.find((record) => record.status === "SUCCEEDED");
  return succeeded ?? matching[matching.length - 1];
}

export function evaluateCompletionProof(
  item: WorkItem,
  approvals?: readonly ApprovalItem[] | null,
  outboxRecords?: readonly OutboxRecord[] | null,
): CompletionProof {
  const approvalId = item.approval_id ?? null;
  const required = item.requires_gate === true || approvalId !== null;

  if (isClosedStatus(item.status)) {
    return {
      required,
      canComplete: false,
      code: "CLOSED",
      approvalId,
      approvalStatus: null,
      outboxId: null,
      outboxStatus: null,
    };
  }
  if (!required) {
    return {
      required: false,
      canComplete: true,
      code: "NO_PROOF_REQUIRED",
      approvalId: null,
      approvalStatus: null,
      outboxId: null,
      outboxStatus: null,
    };
  }
  if (!approvalId) {
    return {
      required: true,
      canComplete: false,
      code: "APPROVAL_MISSING",
      approvalId: null,
      approvalStatus: null,
      outboxId: null,
      outboxStatus: null,
    };
  }
  const approval = (approvals ?? []).find((entry) => entry.approval_id === approvalId) ?? null;
  if (!approval) {
    return {
      required: true,
      canComplete: false,
      code: "APPROVAL_MISSING",
      approvalId,
      approvalStatus: null,
      outboxId: null,
      outboxStatus: null,
    };
  }
  const approvalStatus = approval.status;
  if (approvalStatus === "PENDING_HUMAN_APPROVAL") {
    return {
      required: true,
      canComplete: false,
      code: "WAITING_APPROVAL",
      approvalId,
      approvalStatus,
      outboxId: null,
      outboxStatus: null,
    };
  }
  if (approvalStatus === "REJECTED" || approvalStatus === "EXPIRED" || approvalStatus === "CANCELLED") {
    return {
      required: true,
      canComplete: false,
      code: "APPROVAL_REJECTED",
      approvalId,
      approvalStatus,
      outboxId: null,
      outboxStatus: null,
    };
  }
  if (approvalStatus !== "APPROVED") {
    return {
      required: true,
      canComplete: false,
      code: "WAITING_APPROVAL",
      approvalId,
      approvalStatus,
      outboxId: null,
      outboxStatus: null,
    };
  }
  const outbox = outboxForApproval(outboxRecords, approvalId);
  if (!outbox) {
    return {
      required: true,
      canComplete: false,
      code: "OUTBOX_PENDING",
      approvalId,
      approvalStatus,
      outboxId: null,
      outboxStatus: null,
    };
  }
  if (outbox.status === "SUCCEEDED") {
    return {
      required: true,
      canComplete: true,
      code: "READY",
      approvalId,
      approvalStatus,
      outboxId: outbox.id,
      outboxStatus: outbox.status,
    };
  }
  if (outbox.status === "FAILED") {
    return {
      required: true,
      canComplete: false,
      code: "OUTBOX_FAILED",
      approvalId,
      approvalStatus,
      outboxId: outbox.id,
      outboxStatus: outbox.status,
    };
  }
  if (outbox.status === "DEAD_LETTER") {
    return {
      required: true,
      canComplete: false,
      code: "OUTBOX_DEAD_LETTER",
      approvalId,
      approvalStatus,
      outboxId: outbox.id,
      outboxStatus: outbox.status,
    };
  }
  return {
    required: true,
    canComplete: false,
    code: "OUTBOX_RUNNING",
    approvalId,
    approvalStatus,
    outboxId: outbox.id,
    outboxStatus: outbox.status,
  };
}

export function completionProofMessage(proof: CompletionProof, locale?: string | null): string {
  switch (proof.code) {
    case "CLOSED":
      return say(locale, "This task is already closed.", "هذه المهمة مغلقة بالفعل.");
    case "NO_PROOF_REQUIRED":
      return say(
        locale,
        "This task has no linked approval, so staff can complete it directly.",
        "لا توجد موافقة مرتبطة بهذه المهمة، لذا يمكن للموظف إكمالها مباشرة.",
      );
    case "READY":
      return say(
        locale,
        "Approval approved and outbox execution succeeded. Completion is verified.",
        "تمت الموافقة ونجح التنفيذ عبر صندوق الإرسال. الإكمال موثّق.",
      );
    case "APPROVAL_MISSING":
      return say(
        locale,
        "Completion needs a linked Gate approval before this task can be closed.",
        "يحتاج الإكمال إلى موافقة بوابة مرتبطة قبل إغلاق هذه المهمة.",
      );
    case "WAITING_APPROVAL":
      return say(
        locale,
        "Completion is on hold until a named approver approves the linked action.",
        "الإكمال معلّق حتى يوافق مفوّض محدد بالاسم على الإجراء المرتبط.",
      );
    case "APPROVAL_REJECTED":
      return say(
        locale,
        "The linked approval was rejected or expired, so this task cannot be completed.",
        "تم رفض الموافقة المرتبطة أو انتهت صلاحيتها، لذا لا يمكن إكمال هذه المهمة.",
      );
    case "OUTBOX_PENDING":
      return say(
        locale,
        "The action is approved but has not run through the outbox yet.",
        "تمت الموافقة على الإجراء لكنه لم يُنفّذ عبر صندوق الإرسال بعد.",
      );
    case "OUTBOX_RUNNING":
      return say(
        locale,
        "The approved action is running through the outbox. Wait for the result.",
        "الإجراء المعتمد قيد التنفيذ عبر صندوق الإرسال. انتظر النتيجة.",
      );
    case "OUTBOX_FAILED":
      return say(
        locale,
        "The outbox execution failed. Retry the approved action before completing this task.",
        "فشل التنفيذ عبر صندوق الإرسال. أعد محاولة الإجراء المعتمد قبل إكمال هذه المهمة.",
      );
    case "OUTBOX_DEAD_LETTER":
      return say(
        locale,
        "The outbox action needs manual review and cannot be retried automatically.",
        "إجراء صندوق الإرسال يحتاج إلى مراجعة يدوية ولا يمكن إعادة محاولته تلقائياً.",
      );
  }
}

export type DualControlStatus = "SINGLE" | "NEEDS_TWO" | "ONE_RECORDED" | "COMPLETE";

export interface DualControlState {
  required: boolean;
  requiredCount: number;
  approvedCount: number;
  remaining: number;
  status: DualControlStatus;
  approverIds: string[];
  actorAlreadyApproved: boolean;
  canApprove: boolean;
}

export function requiresDualControl(approval: ApprovalItem): boolean {
  if (approval.requires_dual_approval === true) return true;
  if (String(approval.autonomy_level ?? "").toUpperCase() === "L5") return true;
  if (String(approval.action_class ?? "").toUpperCase() === "HIGH_STAKES") return true;
  return false;
}

export function distinctApproverIds(
  ids: readonly (string | null | undefined)[],
): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of ids) {
    const id = typeof raw === "string" ? raw.trim() : "";
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out;
}

export function dualControlState(
  approval: ApprovalItem,
  actorId?: string | null,
  extraApproverIds: readonly (string | null | undefined)[] = [],
): DualControlState {
  const combined = distinctApproverIds([
    ...(approval.approver_ids ?? []),
    ...extraApproverIds,
  ]);
  const actorAlreadyApproved = !!actorId && combined.includes(actorId);
  const required = requiresDualControl(approval);
  const pending = approval.status === "PENDING_HUMAN_APPROVAL";

  if (!required) {
    const complete = approval.status === "APPROVED";
    return {
      required: false,
      requiredCount: 1,
      approvedCount: combined.length,
      remaining: complete ? 0 : 0,
      status: complete ? "COMPLETE" : "SINGLE",
      approverIds: combined,
      actorAlreadyApproved,
      canApprove: pending && !actorAlreadyApproved,
    };
  }

  if (approval.status === "APPROVED" || combined.length >= 2) {
    return {
      required: true,
      requiredCount: 2,
      approvedCount: Math.max(combined.length, approval.status === "APPROVED" ? 2 : 0),
      remaining: 0,
      status: "COMPLETE",
      approverIds: combined,
      actorAlreadyApproved,
      canApprove: false,
    };
  }

  if (combined.length === 1) {
    return {
      required: true,
      requiredCount: 2,
      approvedCount: 1,
      remaining: 1,
      status: "ONE_RECORDED",
      approverIds: combined,
      actorAlreadyApproved,
      canApprove: pending && !actorAlreadyApproved,
    };
  }

  return {
    required: true,
    requiredCount: 2,
    approvedCount: 0,
    remaining: 2,
    status: "NEEDS_TWO",
    approverIds: combined,
    actorAlreadyApproved,
    canApprove: pending,
  };
}

export function dualControlMessage(state: DualControlState, locale?: string | null): string {
  if (!state.required) {
    return state.status === "COMPLETE"
      ? say(locale, "Single approval complete.", "اكتملت الموافقة الفردية.")
      : say(locale, "One named approver is enough for this action.", "يكفي مفوّض واحد محدد بالاسم لهذا الإجراء.");
  }
  if (state.status === "COMPLETE") {
    return say(
      locale,
      "Two different named approvers have approved this L5 action.",
      "وافق مفوّضان مختلفان محددان بالاسم على هذا الإجراء من المستوى الخامس.",
    );
  }
  if (state.status === "ONE_RECORDED") {
    return say(
      locale,
      "One approval is recorded. A second different named approver is still needed; nothing has run yet.",
      "تم تسجيل موافقة واحدة. لا يزال مطلوباً مفوّض ثانٍ مختلف محدد بالاسم؛ لم يُنفّذ شيء بعد.",
    );
  }
  return say(
    locale,
    "L5 dual control: two different named approvers must approve before anything can run.",
    "الرقابة المزدوجة للمستوى الخامس: يجب أن يوافق مفوّضان مختلفان محددان بالاسم قبل تنفيذ أي شيء.",
  );
}

export function outboxStatusLabel(status: string | null | undefined, locale?: string | null): string {
  const normalized = String(status ?? "").toUpperCase();
  const labels: Record<string, [string, string]> = {
    RUNNING: ["Running", "قيد التنفيذ"],
    SUCCEEDED: ["Completed through the outbox", "اكتمل عبر صندوق الإرسال"],
    FAILED: ["Failed — retry available", "فشل — إعادة المحاولة متاحة"],
    DEAD_LETTER: ["Dead-letter — needs manual review", "رسالة ميتة — تحتاج مراجعة يدوية"],
  };
  const pair = labels[normalized];
  if (pair) return say(locale, pair[0], pair[1]);
  return say(locale, "No outbox record yet", "لا يوجد سجل في صندوق الإرسال بعد");
}

export function outboxRetryable(status: string | null | undefined): boolean {
  return String(status ?? "").toUpperCase() === "FAILED";
}

export function approvalStatusLabel(status: string | null | undefined, locale?: string | null): string {
  const normalized = String(status ?? "").toUpperCase();
  const labels: Record<string, [string, string]> = {
    PENDING_HUMAN_APPROVAL: ["Waiting for approval", "بانتظار الموافقة"],
    APPROVED: ["Approved — ready to run", "معتمد — جاهز للتنفيذ"],
    REJECTED: ["Rejected — closed", "مرفوض — مغلق"],
    EXPIRED: ["Expired", "منتهي الصلاحية"],
    CANCELLED: ["Cancelled", "ملغى"],
  };
  const pair = labels[normalized];
  if (pair) return say(locale, pair[0], pair[1]);
  return say(locale, "Needs review", "بحاجة إلى مراجعة");
}

export function notificationStatusLabel(status: string | null | undefined, locale?: string | null): string {
  const normalized = String(status ?? "").toLowerCase();
  const labels: Record<string, [string, string]> = {
    pending: ["Waiting for attention", "بانتظار الانتباه"],
    dismissed: ["Dismissed in app", "مستبعدة في التطبيق"],
    acknowledged: ["Acknowledged in app", "مؤكدة في التطبيق"],
  };
  const pair = labels[normalized];
  if (pair) return say(locale, pair[0], pair[1]);
  return say(locale, "Notification", "إشعار");
}

export interface DeliveryStateSummary {
  mode: string;
  inAppOnly: boolean;
  quietHoursConfigured: boolean;
  quietHoursActive: boolean | null;
  quietHoursRange: string | null;
  digestConfigured: boolean;
  digestDetails: string | null;
}

export function deliveryStateSummary(
  response: Pick<NotificationsResponse, "delivery_mode" | "quiet_hours" | "digest"> | null | undefined,
): DeliveryStateSummary {
  const mode = response?.delivery_mode ?? "unknown";
  const quiet: QuietHoursState | null | undefined = response?.quiet_hours;
  const quietHoursConfigured = !!quiet;
  const quietHoursActive = quiet ? quiet.active === true : null;
  let quietHoursRange: string | null = null;
  if (quiet && (quiet.start || quiet.end)) {
    quietHoursRange = `${quiet.start ?? "?"}–${quiet.end ?? "?"}${quiet.timezone ? ` (${quiet.timezone})` : ""}`;
  }
  const digest = response?.digest;
  const digestConfigured = !!digest;
  let digestDetails: string | null = null;
  if (digest) {
    const parts: string[] = [];
    if (digest.channel) parts.push(digest.channel);
    if (digest.scheduled === true && digest.next_at) parts.push(digest.next_at);
    digestDetails = parts.length > 0 ? parts.join(" · ") : "scheduled";
  }
  return {
    mode,
    inAppOnly: mode === "staged_in_app",
    quietHoursConfigured,
    quietHoursActive,
    quietHoursRange,
    digestConfigured,
    digestDetails,
  };
}

export function quietHoursMessage(summary: DeliveryStateSummary, locale?: string | null): string {
  if (!summary.quietHoursConfigured) {
    return say(
      locale,
      "Quiet hours are not configured in this response. In-app notifications only; nothing is sent externally.",
      "ساعات الهدوء غير مضبوطة في هذا الرد. الإشعارات داخل التطبيق فقط؛ لا يُرسل شيء خارجياً.",
    );
  }
  const range = summary.quietHoursRange ?? "";
  if (summary.quietHoursActive === true) {
    return say(
      locale,
      `Quiet hours are active${range ? ` (${range})` : ""}. External messages are held; nothing is sent.`,
      `ساعات الهدوء مفعّلة${range ? ` (${range})` : ""}. الرسائل الخارجية مؤجلة؛ لا يُرسل شيء.`,
    );
  }
  return say(
    locale,
    `Quiet hours are configured${range ? ` (${range})` : ""} and currently inactive.`,
    `ساعات الهدوء مضبوطة${range ? ` (${range})` : ""} وغير مفعّلة حالياً.`,
  );
}

export function digestMessage(summary: DeliveryStateSummary, locale?: string | null): string {
  if (!summary.digestConfigured) {
    return say(
      locale,
      "No email, Teams or WhatsApp digest is connected in this deployment.",
      "لا توجد خلاصة بريد أو Teams أو واتساب مرتبطة في هذا النشر.",
    );
  }
  return say(
    locale,
    `Digest configured${summary.digestDetails ? `: ${summary.digestDetails}` : ""}.`,
    `الخلاصة مضبوطة${summary.digestDetails ? `: ${summary.digestDetails}` : ""}.`,
  );
}

export function notificationCounts(
  response: Pick<NotificationsResponse, "counts"> | null | undefined,
): { pending: number; dismissed: number; acknowledged: number } {
  return {
    pending: response?.counts?.pending ?? 0,
    dismissed: response?.counts?.dismissed ?? 0,
    acknowledged: response?.counts?.acknowledged ?? 0,
  };
}

export function evidenceSummary(ids: readonly string[] | undefined | null, locale?: string | null): string {
  const count = (ids ?? []).length;
  if (count === 0) return say(locale, "No evidence links attached.", "لا توجد روابط أدلة مرفقة.");
  return say(
    locale,
    `${count} evidence ${count === 1 ? "item" : "items"} attached.`,
    `${count} ${count === 1 ? "دليل مرفق" : "أدلة مرفقة"}.`,
  );
}

export function formatTimestamp(value: string | null | undefined, locale?: string | null): string {
  if (!value) return say(locale, "Not recorded", "غير مسجل");
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const formatted = new Intl.DateTimeFormat(locale === "ar" ? "ar" : "en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
  return formatted;
}

export function displayParty(value: string | null | undefined, locale?: string | null): string {
  const raw = (value ?? "").trim();
  if (!raw) return say(locale, "Unassigned", "غير مسند");
  if (raw.startsWith("syn-actor-")) {
    const tail = raw.slice("syn-actor-".length);
    const labels: Record<string, [string, string]> = {
      principal: ["Principal", "المدير"],
      teacher: ["Teacher", "المعلم"],
      nurse: ["School Nurse", "ممرضة المدرسة"],
      attendance_officer: ["Attendance Officer", "مسؤول الحضور"],
      counselor: ["Counselor", "المرشد الطلابي"],
      senco: ["SENCO / Inclusion Lead", "مسؤول الدمج"],
      finance: ["Finance / Bursar", "المالية"],
      registrar: ["Registrar", "كاتب القيد"],
      admin: ["Admin", "الإدارة"],
    };
    const pair = labels[tail];
    if (pair) return say(locale, pair[0], pair[1]);
  }
  return raw;
}

export function reasonValidationError(
  action: "reject" | "request-changes" | "handoff",
  reason: string,
  locale?: string | null,
): string | null {
  if (reason.trim().length > 0) return null;
  if (action === "reject") {
    return say(locale, "Add a short reason before rejecting this action.", "أضف سبباً قصيراً قبل رفض هذا الإجراء.");
  }
  if (action === "request-changes") {
    return say(
      locale,
      "Add a short reason so the proposer knows what to change.",
      "أضف سبباً قصيراً ليعرف مقدّم الطلب ما يجب تغييره.",
    );
  }
  return say(locale, "Add a short reason for the handoff.", "أضف سبباً قصيراً للتسليم.");
}

export type ApprovalFilter = "waiting" | "decided" | "all";

export function filterApprovals(
  items: readonly ApprovalItem[],
  filter: ApprovalFilter,
): ApprovalItem[] {
  return items.filter((item) => {
    const status = String(item.status ?? "").toUpperCase();
    if (filter === "all") return true;
    if (filter === "waiting") return status === "PENDING_HUMAN_APPROVAL";
    return status !== "PENDING_HUMAN_APPROVAL";
  });
}

export function approvalFilterLabel(filter: ApprovalFilter, locale?: string | null): string {
  const labels: Record<ApprovalFilter, [string, string]> = {
    waiting: ["Waiting", "بانتظار القرار"],
    decided: ["Decided", "تم البت فيها"],
    all: ["All approvals", "كل الموافقات"],
  };
  const pair = labels[filter];
  return say(locale, pair[0], pair[1]);
}

export function decisionEventLabel(event: string | null | undefined, locale?: string | null): string {
  const normalized = String(event ?? "").toLowerCase();
  const labels: Record<string, [string, string]> = {
    created: ["Created", "أُنشئت"],
    started: ["Started", "بدأت"],
    handoff: ["Handed off", "سُلّمت"],
    approval_linked: ["Approval linked", "رُبطت الموافقة"],
    blocked: ["Blocked", "أُوقفت"],
    cancelled: ["Cancelled", "أُلغيت"],
    completed: ["Completed", "اكتملت"],
    updated: ["Updated", "حُدّثت"],
  };
  const pair = labels[normalized];
  if (pair) return say(locale, pair[0], pair[1]);
  return say(locale, "Recorded", "مسجّل");
}
