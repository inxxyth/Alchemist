import { useEffect, useMemo, useState, type ReactElement } from "react";

import { direction } from "../../i18n";
import {
  createWorkQueueApi,
  isRefusalError,
  queueErrorCode,
  queueErrorText,
} from "./api";
import {
  approvalFilterLabel,
  approvalStatusLabel,
  classifyTaskLane,
  completionProofMessage,
  decisionEventLabel,
  deliveryStateSummary,
  digestMessage,
  displayParty,
  dualControlMessage,
  dualControlState,
  evaluateCompletionProof,
  evidenceSummary,
  filterApprovals,
  filterTasks,
  formatTimestamp,
  notificationCounts,
  notificationStatusLabel,
  outboxForApproval,
  outboxRetryable,
  outboxStatusLabel,
  queueTabLabel,
  quietHoursMessage,
  reasonValidationError,
  requiresDualControl,
  say,
  slaInfo,
  slaLabel,
  taskFilterLabel,
  taskLaneLabel,
  taskStatusLabel,
  QUEUE_TABS,
  TASK_FILTERS,
  type ApprovalFilter,
  type CompletionProof,
  type QueueTab,
} from "./model";
import type {
  ApprovalItem,
  ApprovalsResponse,
  CreateTaskInput,
  DecisionItem,
  HandoffItem,
  NotificationsResponse,
  OutboxRecord,
  TaskFilter,
  WorkItem,
  WorkQueueSurfaceProps,
} from "./types";
import "./work-queue.css";

const noop = (): void => {};

function LoadingBlock({ label }: { label: string }): ReactElement {
  return (
    <div className="alan-queue-state alan-queue-loading" role="status" aria-live="polite" aria-busy="true">
      <span className="alan-queue-spinner" aria-hidden="true" />
      <p>{label}</p>
    </div>
  );
}

export function ErrorBlock({
  error,
  locale,
  onRetry,
}: {
  error: unknown;
  locale: WorkQueueSurfaceProps["locale"];
  onRetry?: () => void;
}): ReactElement {
  const refusal = isRefusalError(error);
  const code = queueErrorCode(error);
  return (
    <div
      className={refusal ? "alan-queue-state alan-queue-refusal" : "alan-queue-state alan-queue-error"}
      role="alert"
      lang={locale}
      dir={direction(locale)}
      data-refusal-code={code}
      data-error-kind={refusal ? "refusal" : "error"}
    >
      <p className="alan-queue-state-title">
        {refusal
          ? say(locale, "That action is blocked for now", "هذا الإجراء محجوب حالياً")
          : say(locale, "That could not be completed", "تعذر إكمال ذلك")}
      </p>
      <p>{queueErrorText(error, locale)}</p>
      {onRetry ? (
        <button type="button" className="alan-queue-button alan-queue-button-quiet" onClick={onRetry}>
          {say(locale, "Try again", "المحاولة مرة أخرى")}
        </button>
      ) : null}
    </div>
  );
}

export function TaskCard({
  item,
  locale,
  actorId,
  proof,
  onComplete,
  busy,
  nowMs,
}: {
  item: WorkItem;
  locale: WorkQueueSurfaceProps["locale"];
  actorId?: string;
  proof?: CompletionProof;
  onComplete?: (item: WorkItem) => void;
  busy?: boolean;
  nowMs?: number;
}): ReactElement {
  const resolvedProof = proof ?? evaluateCompletionProof(item);
  const sla = slaInfo(item, nowMs);
  const lane = classifyTaskLane(item);
  const closed = item.status === "DONE" || item.status === "CANCELLED";
  const titleId = `alan-queue-task-title-${item.item_id}`;
  const proofId = `alan-queue-task-proof-${item.item_id}`;
  const canComplete = resolvedProof.canComplete && !closed;
  return (
    <article
      className="alan-queue-card"
      data-item-id={item.item_id}
      data-status={item.status}
      data-sla={sla.status}
      data-lane={lane}
      data-proof={resolvedProof.code}
      aria-labelledby={titleId}
    >
      <header className="alan-queue-card-head">
        <div>
          <h3 className="alan-queue-card-title" id={titleId}>
            {item.title}
          </h3>
          <p className="alan-queue-card-sub">
            <span className="alan-queue-chip">{taskStatusLabel(item.status, locale)}</span>
            <span className="alan-queue-chip">{taskLaneLabel(lane, locale)}</span>
            <span
              className={
                sla.status === "OVERDUE"
                  ? "alan-queue-chip alan-queue-chip-warn"
                  : "alan-queue-chip"
              }
              data-sla-badge={sla.status}
            >
              {slaLabel(sla, locale)}
            </span>
          </p>
        </div>
        <p className="alan-queue-id" data-item-ref>
          {item.item_id}
        </p>
      </header>

      <dl className="alan-queue-meta">
        <div>
          <dt>{say(locale, "Owner", "المسؤول")}</dt>
          <dd>{displayParty(item.owner_id, locale)}</dd>
        </div>
        <div>
          <dt>{say(locale, "Due", "الاستحقاق")}</dt>
          <dd>{item.due_at ? formatTimestamp(item.due_at, locale) : say(locale, "No due date", "بدون تاريخ استحقاق")}</dd>
        </div>
        <div>
          <dt>{say(locale, "Source", "المصدر")}</dt>
          <dd>{item.source}</dd>
        </div>
        <div>
          <dt>{say(locale, "Evidence", "الأدلة")}</dt>
          <dd>{evidenceSummary(item.evidence_refs, locale)}</dd>
        </div>
      </dl>

      {item.evidence_refs.length > 0 ? (
        <ul className="alan-queue-evidence" aria-label={say(locale, "Evidence links", "روابط الأدلة")}>
          {item.evidence_refs.map((ref) => (
            <li key={ref}>{ref}</li>
          ))}
        </ul>
      ) : null}

      {sla.escalation ? (
        <p className="alan-queue-escalation" data-escalation={sla.escalation}>
          {say(locale, "SLA escalation", "تصعيد مستوى الخدمة")}: {sla.escalation}
        </p>
      ) : null}

      <div className="alan-queue-proof" id={proofId} data-proof-code={resolvedProof.code}>
        <p>{completionProofMessage(resolvedProof, locale)}</p>
        {resolvedProof.approvalId ? (
          <p className="alan-queue-proof-line">
            <a
              className="alan-queue-link"
              href={`#alan-queue-approval-${encodeURIComponent(resolvedProof.approvalId)}`}
              data-approval-id={resolvedProof.approvalId}
            >
              {say(locale, "Linked approval", "الموافقة المرتبطة")}: {resolvedProof.approvalId}
            </a>
            <span className="alan-queue-proof-status" data-approval-status={resolvedProof.approvalStatus ?? "missing"}>
              {resolvedProof.approvalStatus
                ? approvalStatusLabel(resolvedProof.approvalStatus, locale)
                : say(locale, "Approval record not loaded", "لم يتم تحميل سجل الموافقة")}
            </span>
          </p>
        ) : null}
        {resolvedProof.outboxId ? (
          <p className="alan-queue-proof-line" data-outbox-id={resolvedProof.outboxId}>
            {say(locale, "Outbox", "صندوق الإرسال")}: {resolvedProof.outboxId} ·{" "}
            {outboxStatusLabel(resolvedProof.outboxStatus, locale)}
          </p>
        ) : null}
      </div>

      {!closed ? (
        <div className="alan-queue-actions">
          <button
            type="button"
            className="alan-queue-button"
            data-action="complete-task"
            disabled={!canComplete || busy === true || !onComplete}
            aria-describedby={proofId}
            onClick={() => {
              if (canComplete && onComplete) onComplete(item);
            }}
          >
            {busy
              ? say(locale, "Working…", "جارٍ العمل…")
              : say(locale, "Complete task", "إكمال المهمة")}
          </button>
          {!canComplete && !resolvedProof.canComplete ? (
            <span className="alan-queue-hint">
              {say(locale, "Proof required before completion", "الإثبات مطلوب قبل الإكمال")}
            </span>
          ) : null}
        </div>
      ) : null}
      <p className="alan-queue-sr-only" data-actor-ref={actorId ?? ""}>
        {actorId ? displayParty(actorId, locale) : ""}
      </p>
    </article>
  );
}

export function TasksSection({
  items,
  locale,
  actorId,
  filter,
  onFilterChange,
  approvals,
  outboxRecords,
  onComplete,
  busyKey,
  loading,
  error,
  onRetry,
  nowMs,
}: {
  items: WorkItem[];
  locale: WorkQueueSurfaceProps["locale"];
  actorId?: string;
  filter: TaskFilter;
  onFilterChange?: (filter: TaskFilter) => void;
  approvals: ApprovalItem[];
  outboxRecords: OutboxRecord[];
  onComplete?: (item: WorkItem) => void;
  busyKey?: string | null;
  loading?: boolean;
  error?: unknown | null;
  onRetry?: () => void;
  nowMs?: number;
}): ReactElement {
  const visible = filterTasks(items, filter, actorId);
  return (
    <section className="alan-queue-section" aria-labelledby="alan-queue-tasks-title" data-section="tasks">
      <div className="alan-queue-section-head">
        <div>
          <h2 className="alan-queue-section-title" id="alan-queue-tasks-title">
            {say(locale, "Shared task list", "قائمة المهام المشتركة")}
          </h2>
          <p className="alan-queue-section-sub">
            {say(
              locale,
              "Tasks between staff and Alan. Completion needs approved Gate and outbox proof when an action is linked.",
              "مهام بين الموظفين وآلان. يتطلب الإكمال إثبات موافقة البوابة وتنفيذ صندوق الإرسال عند ربط إجراء.",
            )}
          </p>
        </div>
        <p className="alan-queue-count" data-task-count={visible.length}>
          {say(locale, `${visible.length} shown`, `يظهر ${visible.length}`)}
        </p>
      </div>

      <div className="alan-queue-filters" role="tablist" aria-label={say(locale, "Task filters", "مرشحات المهام")}>
        {TASK_FILTERS.map((entry) => (
          <button
            key={entry}
            type="button"
            role="tab"
            aria-selected={filter === entry}
            className={filter === entry ? "alan-queue-tab alan-queue-tab-active" : "alan-queue-tab"}
            data-filter={entry}
            onClick={() => onFilterChange?.(entry)}
          >
            {taskFilterLabel(entry, locale)}
          </button>
        ))}
      </div>

      {loading ? (
        <LoadingBlock label={say(locale, "Loading work queue…", "جارٍ تحميل قائمة العمل…")} />
      ) : error ? (
        <ErrorBlock error={error} locale={locale} onRetry={onRetry} />
      ) : visible.length === 0 ? (
        <p className="alan-queue-empty" data-empty="tasks">
          {say(locale, "No tasks match this view.", "لا توجد مهام تطابق هذا العرض.")}
        </p>
      ) : (
        <div className="alan-queue-cards">
          {visible.map((item) => (
            <TaskCard
              key={item.item_id}
              item={item}
              locale={locale}
              actorId={actorId}
              proof={evaluateCompletionProof(item, approvals, outboxRecords)}
              onComplete={onComplete}
              busy={busyKey === `task:${item.item_id}`}
              nowMs={nowMs}
            />
          ))}
        </div>
      )}
    </section>
  );
}

export function HandoffsSection({
  handoffs,
  locale,
  loading,
  error,
  onRetry,
}: {
  handoffs: HandoffItem[];
  locale: WorkQueueSurfaceProps["locale"];
  loading?: boolean;
  error?: unknown | null;
  onRetry?: () => void;
}): ReactElement {
  return (
    <section className="alan-queue-section" aria-labelledby="alan-queue-handoffs-title" data-section="handoffs">
      <h2 className="alan-queue-section-title" id="alan-queue-handoffs-title">
        {say(locale, "Handoffs", "التسليمات")}
      </h2>
      <p className="alan-queue-section-sub">
        {say(locale, "Recorded transfers of ownership with their reason.", "عمليات نقل الملكية المسجلة مع سببها.")}
      </p>
      {loading ? (
        <LoadingBlock label={say(locale, "Loading handoffs…", "جارٍ تحميل التسليمات…")} />
      ) : error ? (
        <ErrorBlock error={error} locale={locale} onRetry={onRetry} />
      ) : handoffs.length === 0 ? (
        <p className="alan-queue-empty" data-empty="handoffs">
          {say(locale, "No handoffs recorded yet.", "لم تُسجّل أي تسليمات بعد.")}
        </p>
      ) : (
        <ul className="alan-queue-list">
          {handoffs.map((handoff) => (
            <li key={handoff.handoff_id} className="alan-queue-card" data-handoff-id={handoff.handoff_id}>
              <h3 className="alan-queue-card-title">{handoff.title}</h3>
              <dl className="alan-queue-meta">
                <div>
                  <dt>{say(locale, "From", "من")}</dt>
                  <dd>{displayParty(handoff.from_owner_id ?? null, locale)}</dd>
                </div>
                <div>
                  <dt>{say(locale, "To", "إلى")}</dt>
                  <dd>{displayParty(handoff.to_owner_id ?? handoff.current_owner_id ?? null, locale)}</dd>
                </div>
                <div>
                  <dt>{say(locale, "At", "الوقت")}</dt>
                  <dd>{formatTimestamp(handoff.at, locale)}</dd>
                </div>
              </dl>
              {handoff.reason ? (
                <p className="alan-queue-note">
                  {say(locale, "Reason", "السبب")}: {handoff.reason}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function DecisionLogSection({
  decisions,
  locale,
  loading,
  error,
  onRetry,
}: {
  decisions: DecisionItem[];
  locale: WorkQueueSurfaceProps["locale"];
  loading?: boolean;
  error?: unknown | null;
  onRetry?: () => void;
}): ReactElement {
  return (
    <section className="alan-queue-section" aria-labelledby="alan-queue-decisions-title" data-section="decisions">
      <h2 className="alan-queue-section-title" id="alan-queue-decisions-title">
        {say(locale, "Decision log", "سجل القرارات")}
      </h2>
      <p className="alan-queue-section-sub">
        {say(locale, "Append-only record of real outcomes and handoffs.", "سجل غير قابل للتعديل للنتائج الحقيقية والتسليمات.")}
      </p>
      {loading ? (
        <LoadingBlock label={say(locale, "Loading decision log…", "جارٍ تحميل سجل القرارات…")} />
      ) : error ? (
        <ErrorBlock error={error} locale={locale} onRetry={onRetry} />
      ) : decisions.length === 0 ? (
        <p className="alan-queue-empty" data-empty="decisions">
          {say(locale, "No decisions recorded yet.", "لم تُسجّل أي قرارات بعد.")}
        </p>
      ) : (
        <ol className="alan-queue-list">
          {decisions.map((entry) => (
            <li key={entry.decision_id} className="alan-queue-card" data-decision-id={entry.decision_id}>
              <h3 className="alan-queue-card-title">{entry.title}</h3>
              <p className="alan-queue-card-sub">
                <span className="alan-queue-chip">{decisionEventLabel(entry.event, locale)}</span>
                <span className="alan-queue-chip">{formatTimestamp(entry.at, locale)}</span>
                <span>{displayParty(entry.actor_id, locale)}</span>
              </p>
              {entry.note ? <p className="alan-queue-note">{entry.note}</p> : null}
              {entry.approval_id || entry.outbox_id || entry.outcome_ref ? (
                <p className="alan-queue-proof-line">
                  {entry.approval_id ? `${say(locale, "Approval", "الموافقة")}: ${entry.approval_id}` : null}
                  {entry.outbox_id ? ` · ${say(locale, "Outbox", "صندوق الإرسال")}: ${entry.outbox_id}` : null}
                  {entry.outcome_ref ? ` · ${say(locale, "Outcome", "النتيجة")}: ${entry.outcome_ref}` : null}
                </p>
              ) : null}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function ApprovalCard({
  approval,
  locale,
  actorId,
  outboxRecords,
  partialApprovers,
  reason,
  onReasonChange,
  onApprove,
  onReject,
  onRequestChanges,
  onExecute,
  onRetry,
  onSelect,
  busy,
}: {
  approval: ApprovalItem;
  locale: WorkQueueSurfaceProps["locale"];
  actorId?: string;
  outboxRecords: OutboxRecord[];
  partialApprovers?: Record<string, string[]>;
  reason?: string;
  onReasonChange?: (value: string) => void;
  onApprove?: (approval: ApprovalItem) => void;
  onReject?: (approval: ApprovalItem) => void;
  onRequestChanges?: (approval: ApprovalItem) => void;
  onExecute?: (approval: ApprovalItem) => void;
  onRetry?: (approval: ApprovalItem) => void;
  onSelect?: (approval: ApprovalItem) => void;
  busy?: boolean;
}): ReactElement {
  const status = String(approval.status ?? "").toUpperCase();
  const pending = status === "PENDING_HUMAN_APPROVAL";
  const approved = status === "APPROVED";
  const dual = dualControlState(approval, actorId, partialApprovers?.[approval.approval_id] ?? []);
  const dualRequired = requiresDualControl(approval);
  const outbox = outboxForApproval(outboxRecords, approval.approval_id);
  const titleId = `alan-queue-approval-title-${approval.approval_id}`;
  const reasonId = `alan-queue-approval-reason-${approval.approval_id}`;
  const recipientsText =
    approval.audience?.trim() ||
    (approval.recipients && approval.recipients.length > 0 ? approval.recipients.join(", ") : "") ||
    "";
  const channelText =
    approval.channel_label?.trim() ||
    approval.destination_label?.trim() ||
    approval.destination ||
    "";
  const policyChecks = approval.policy_checks ?? [];

  return (
    <article
      id={`alan-queue-approval-${approval.approval_id}`}
      className="alan-queue-card alan-queue-approval-card"
      data-approval-id={approval.approval_id}
      data-status={approval.status}
      data-autonomy={approval.autonomy_level}
      data-dual-required={dualRequired ? "true" : "false"}
      data-dual-status={dual.status}
      data-outbox-status={outbox?.status ?? "none"}
      aria-labelledby={titleId}
      onClick={onSelect ? () => onSelect(approval) : undefined}
    >
      <header className="alan-queue-card-head">
        <div>
          <h3 className="alan-queue-card-title" id={titleId}>
            {approval.title}
          </h3>
          <p className="alan-queue-card-sub">
            <span className="alan-queue-chip">{approvalStatusLabel(approval.status, locale)}</span>
            <span className="alan-queue-chip">{approval.action_type_label ?? approval.action_type}</span>
            <span className="alan-queue-chip">{approval.autonomy_level}</span>
            {dualRequired ? (
              <span className="alan-queue-chip alan-queue-chip-warn">
                {say(locale, "L5 dual control", "رقابة مزدوجة L5")}
              </span>
            ) : null}
          </p>
        </div>
        <p className="alan-queue-id">{approval.approval_id}</p>
      </header>

      <p className="alan-queue-note">{approval.rationale}</p>

      <section className="alan-queue-subblock" aria-label={say(locale, "Recipients and content", "المستلمون والمحتوى")}>
        <h4 className="alan-queue-subtitle">{say(locale, "Recipients and content", "المستلمون والمحتوى")}</h4>
        <p>
          <strong>{say(locale, "Recipients", "المستلمون")}:</strong>{" "}
          {recipientsText || say(locale, "Recipients are not listed in this approval record.", "المستلمون غير مذكورين في سجل الموافقة هذا.")}
        </p>
        <p>
          <strong>{say(locale, "Channel", "القناة")}:</strong>{" "}
          {channelText || say(locale, "Channel not recorded.", "القناة غير مسجلة.")}
        </p>
        {approval.subject ? (
          <p>
            <strong>{say(locale, "Subject", "الموضوع")}:</strong> {approval.subject}
          </p>
        ) : null}
        {approval.body ? (
          <p className="alan-queue-content">{approval.body}</p>
        ) : (
          <p>{say(locale, "No message content was attached to this approval.", "لم يُرفق محتوى رسالة بهذه الموافقة.")}</p>
        )}
      </section>

      <section className="alan-queue-subblock" aria-label={say(locale, "Evidence and checks", "الأدلة والفحوص")}>
        <h4 className="alan-queue-subtitle">{say(locale, "Evidence and policy checks", "الأدلة وفحوص السياسة")}</h4>
        <p>{evidenceSummary(approval.evidence_ids, locale)}</p>
        {approval.evidence_ids.length > 0 ? (
          <ul className="alan-queue-evidence">
            {approval.evidence_ids.map((ref) => (
              <li key={ref}>{ref}</li>
            ))}
          </ul>
        ) : null}
        {policyChecks.length > 0 ? (
          <ul className="alan-queue-checks">
            {policyChecks.map((check, index) => {
              const label = check.name ?? check.check ?? check.rule ?? `policy_check_${index + 1}`;
              const passed = check.passed === true || String(check.status ?? "").toLowerCase() === "passed";
              const detail = check.detail ?? check.note ?? "";
              return (
                <li key={`${label}-${index}`} data-check-status={passed ? "passed" : String(check.status ?? "noted")}>
                  {label}: {passed ? say(locale, "passed", "ناجح") : check.status ?? say(locale, "recorded", "مسجّل")}
                  {detail ? ` — ${detail}` : ""}
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="alan-queue-hint">
            {say(locale, "No policy checks were included with this action.", "لم تُدرج فحوص سياسة مع هذا الإجراء.")}
          </p>
        )}
        {approval.risk_notes.length > 0 ? (
          <ul className="alan-queue-risks" aria-label={say(locale, "Risk notes", "ملاحظات المخاطر")}>
            {approval.risk_notes.map((note, index) => (
              <li key={`${note}-${index}`}>{note}</li>
            ))}
          </ul>
        ) : null}
        {approval.linked_investigations.length > 0 ? (
          <p>
            <strong>{say(locale, "Linked investigations", "التحقيقات المرتبطة")}:</strong>{" "}
            {approval.linked_investigations.join(", ")}
          </p>
        ) : null}
      </section>

      <section className="alan-queue-subblock" aria-label={say(locale, "Approval state", "حالة الموافقة")}>
        <h4 className="alan-queue-subtitle">{say(locale, "Approval state", "حالة الموافقة")}</h4>
        <p data-dual-message>{dualControlMessage(dual, locale)}</p>
        {dual.required ? (
          <p className="alan-queue-dual" data-dual-approved={dual.approvedCount} data-dual-required-count={dual.requiredCount}>
            {say(locale, "Required approvers", "المفوّضون المطلوبون")}: {dual.requiredCount} ·{" "}
            {say(locale, "Recorded distinct approvers", "المفوّضون المختلفون المسجّلون")}: {dual.approvedCount}
            {dual.approverIds.length > 0
              ? ` (${dual.approverIds.map((id) => displayParty(id, locale)).join(", ")})`
              : ""}
          </p>
        ) : null}
        {approval.required_approver_roles.length > 0 ? (
          <p>
            <strong>{say(locale, "Required roles", "الأدوار المطلوبة")}:</strong>{" "}
            {approval.required_approver_roles.join(", ")}
          </p>
        ) : null}
        <p>
          <strong>{say(locale, "Prepared by", "أُعدّت بواسطة")}:</strong> {displayParty(approval.prepared_by, locale)}
          {" · "}
          <strong>{say(locale, "Created", "أُنشئت")}:</strong> {formatTimestamp(approval.created_at, locale)}
          {" · "}
          <strong>{say(locale, "Expires", "تنتهي")}:</strong> {formatTimestamp(approval.expires_at, locale)}
        </p>
        {approval.decision_reason ? (
          <p>
            <strong>{say(locale, "Decision reason", "سبب القرار")}:</strong> {approval.decision_reason}
          </p>
        ) : null}
        {approval.why_this ? <p>{approval.why_this}</p> : null}
        {approval.next_step ? <p className="alan-queue-hint">{approval.next_step}</p> : null}
        {approval.rework_prompt ? <p className="alan-queue-note">{approval.rework_prompt}</p> : null}
        {approval.message ? (
          <p className="alan-queue-banner" role="status">
            {approval.message}
          </p>
        ) : null}
      </section>

      <section className="alan-queue-subblock" aria-label={say(locale, "Outbox status", "حالة صندوق الإرسال")}>
        <h4 className="alan-queue-subtitle">{say(locale, "Outbox status", "حالة صندوق الإرسال")}</h4>
        <p data-outbox-status-line={outbox?.status ?? "none"}>
          {outbox
            ? `${outboxStatusLabel(outbox.status, locale)} (${say(locale, "attempts", "المحاولات")}: ${outbox.attempts}/${outbox.max_attempts})`
            : outboxStatusLabel(null, locale)}
        </p>
        {outbox?.status === "FAILED" ? (
          <p className="alan-queue-hint">
            {say(locale, "The outbox failure is safe to retry from the retry action; nothing was sent or changed.", "يمكن إعادة محاولة فشل صندوق الإرسال بأمان؛ لم يُرسل أو يُغيّر شيء.")}
          </p>
        ) : null}
        {outbox?.status === "DEAD_LETTER" ? (
          <p className="alan-queue-warn">
            {say(locale, "This action has exhausted its retries and needs manual review. Retry is not available here.", "استنفد هذا الإجراء محاولاته ويحتاج إلى مراجعة يدوية. إعادة المحاولة غير متاحة هنا.")}
          </p>
        ) : null}
      </section>

      {pending ? (
        <div className="alan-queue-decision">
          <label className="alan-queue-label" htmlFor={reasonId}>
            {say(locale, "Reason (required to reject or request changes)", "السبب (مطلوب للرفض أو طلب التغييرات)")}
          </label>
          <textarea
            id={reasonId}
            className="alan-queue-textarea"
            value={reason ?? ""}
            onChange={(event) => (onReasonChange ?? noop)(event.target.value)}
            rows={2}
          />
        </div>
      ) : null}

      <div className="alan-queue-actions">
        {pending && dual.canApprove ? (
          <button
            type="button"
            className="alan-queue-button"
            data-action="approve"
            disabled={busy === true || !onApprove}
            onClick={(event) => {
              event.stopPropagation();
              onApprove?.(approval);
            }}
          >
            {say(locale, "Approve", "موافقة")}
          </button>
        ) : null}
        {pending && dual.required && dual.actorAlreadyApproved && dual.status !== "COMPLETE" ? (
          <span className="alan-queue-hint" data-action="waiting-second-approver">
            {say(locale, "Waiting for a second different named approver. You cannot approve twice.", "بانتظار مفوّض ثانٍ مختلف محدد بالاسم. لا يمكنك الموافقة مرتين.")}
          </span>
        ) : null}
        {pending ? (
          <>
            <button
              type="button"
              className="alan-queue-button alan-queue-button-danger"
              data-action="reject"
              disabled={busy === true || !onReject}
              onClick={(event) => {
                event.stopPropagation();
                onReject?.(approval);
              }}
            >
              {say(locale, "Reject", "رفض")}
            </button>
            <button
              type="button"
              className="alan-queue-button alan-queue-button-quiet"
              data-action="request-changes"
              disabled={busy === true || !onRequestChanges}
              onClick={(event) => {
                event.stopPropagation();
                onRequestChanges?.(approval);
              }}
            >
              {say(locale, "Request changes", "طلب تغييرات")}
            </button>
          </>
        ) : null}
        {approved && !outbox ? (
          <button
            type="button"
            className="alan-queue-button"
            data-action="execute"
            disabled={busy === true || !onExecute}
            onClick={(event) => {
              event.stopPropagation();
              onExecute?.(approval);
            }}
          >
            {say(locale, "Run approved action", "تنفيذ الإجراء المعتمد")}
          </button>
        ) : null}
        {approved && outbox && outboxRetryable(outbox.status) ? (
          <button
            type="button"
            className="alan-queue-button"
            data-action="retry"
            disabled={busy === true || !onRetry}
            onClick={(event) => {
              event.stopPropagation();
              onRetry?.(approval);
            }}
          >
            {say(locale, "Retry approved action", "إعادة محاولة الإجراء المعتمد")}
          </button>
        ) : null}
        {approved && outbox && outbox.status === "SUCCEEDED" ? (
          <span className="alan-queue-hint" data-action-state="completed">
            {say(locale, "Executed through the replay-safe outbox.", "نُفّذ عبر صندوق الإرسال الآمن من التكرار.")}
          </span>
        ) : null}
        {approved && outbox && outbox.status === "RUNNING" ? (
          <span className="alan-queue-hint" data-action-state="running">
            {say(locale, "Running through the outbox. Wait for the result.", "قيد التنفيذ عبر صندوق الإرسال. انتظر النتيجة.")}
          </span>
        ) : null}
      </div>
    </article>
  );
}

export function ApprovalsSection({
  approvals,
  counts,
  outboxRecords,
  locale,
  actorId,
  partialApprovers,
  filter,
  onFilterChange,
  onSelect,
  reasonFor,
  onReasonChange,
  onApprove,
  onReject,
  onRequestChanges,
  onExecute,
  onRetry,
  busyKey,
  loading,
  error,
  onRetryLoad,
}: {
  approvals: ApprovalItem[];
  counts?: { pending: number; deferred: number; approved: number; rejected: number };
  outboxRecords: OutboxRecord[];
  locale: WorkQueueSurfaceProps["locale"];
  actorId?: string;
  partialApprovers?: Record<string, string[]>;
  filter: ApprovalFilter;
  onFilterChange?: (filter: ApprovalFilter) => void;
  onSelect?: (approval: ApprovalItem) => void;
  reasonFor?: (approvalId: string) => string;
  onReasonChange?: (approvalId: string, value: string) => void;
  onApprove?: (approval: ApprovalItem) => void;
  onReject?: (approval: ApprovalItem) => void;
  onRequestChanges?: (approval: ApprovalItem) => void;
  onExecute?: (approval: ApprovalItem) => void;
  onRetry?: (approval: ApprovalItem) => void;
  busyKey?: string | null;
  loading?: boolean;
  error?: unknown | null;
  onRetryLoad?: () => void;
}): ReactElement {
  const visible = filterApprovals(approvals, filter);
  const pendingCount = counts?.pending ?? approvals.filter((item) => item.status === "PENDING_HUMAN_APPROVAL").length;
  const approvedCount = counts?.approved ?? approvals.filter((item) => item.status === "APPROVED").length;
  return (
    <section className="alan-queue-section" aria-labelledby="alan-queue-approvals-title" data-section="approvals">
      <div className="alan-queue-section-head">
        <div>
          <h2 className="alan-queue-section-title" id="alan-queue-approvals-title">
            {say(locale, "Approval inbox", "صندوق الموافقات")}
          </h2>
          <p className="alan-queue-section-sub">
            {say(
              locale,
              "No action executes or sends on its own. Approve, reject or request changes with a reason; running an approved action is a separate explicit step.",
              "لا يُنفّذ أو يُرسل أي إجراء تلقائياً. وافق أو ارفض أو اطلب تغييرات مع سبب؛ وتنفيذ الإجراء المعتمد خطوة منفصلة وصريحة.",
            )}
          </p>
        </div>
        <p className="alan-queue-count" data-approval-counts={`pending:${pendingCount},approved:${approvedCount}`}>
          {say(locale, `Waiting: ${pendingCount} · Approved: ${approvedCount}`, `بانتظار القرار: ${pendingCount} · معتمد: ${approvedCount}`)}
        </p>
      </div>

      <div className="alan-queue-filters" role="tablist" aria-label={say(locale, "Approval filters", "مرشحات الموافقات")}>
        {(["waiting", "decided", "all"] as ApprovalFilter[]).map((entry) => (
          <button
            key={entry}
            type="button"
            role="tab"
            aria-selected={filter === entry}
            className={filter === entry ? "alan-queue-tab alan-queue-tab-active" : "alan-queue-tab"}
            data-approval-filter={entry}
            onClick={() => onFilterChange?.(entry)}
          >
            {approvalFilterLabel(entry, locale)}
          </button>
        ))}
      </div>

      {loading ? (
        <LoadingBlock label={say(locale, "Loading approvals…", "جارٍ تحميل الموافقات…")} />
      ) : error ? (
        <ErrorBlock error={error} locale={locale} onRetry={onRetryLoad} />
      ) : visible.length === 0 ? (
        <p className="alan-queue-empty" data-empty="approvals">
          {say(locale, "No approvals match this view.", "لا توجد موافقات تطابق هذا العرض.")}
        </p>
      ) : (
        <div className="alan-queue-cards">
          {visible.map((approval) => (
            <ApprovalCard
              key={approval.approval_id}
              approval={approval}
              locale={locale}
              actorId={actorId}
              outboxRecords={outboxRecords}
              partialApprovers={partialApprovers}
              reason={reasonFor ? reasonFor(approval.approval_id) : ""}
              onReasonChange={
                onReasonChange ? (value) => onReasonChange(approval.approval_id, value) : undefined
              }
              onApprove={onApprove}
              onReject={onReject}
              onRequestChanges={onRequestChanges}
              onExecute={onExecute}
              onRetry={onRetry}
              onSelect={onSelect}
              busy={busyKey === `approval:${approval.approval_id}`}
            />
          ))}
        </div>
      )}
    </section>
  );
}

export function NotificationsSection({
  response,
  locale,
  onDismiss,
  onAcknowledge,
  busyKey,
  loading,
  error,
  onRetry,
}: {
  response: NotificationsResponse | null;
  locale: WorkQueueSurfaceProps["locale"];
  onDismiss?: (notificationId: string) => void;
  onAcknowledge?: (notificationId: string) => void;
  busyKey?: string | null;
  loading?: boolean;
  error?: unknown | null;
  onRetry?: () => void;
}): ReactElement {
  const summary = deliveryStateSummary(response);
  const counts = notificationCounts(response);
  const items = response?.notifications ?? [];
  return (
    <section className="alan-queue-section" aria-labelledby="alan-queue-notifications-title" data-section="notifications">
      <div className="alan-queue-section-head">
        <div>
          <h2 className="alan-queue-section-title" id="alan-queue-notifications-title">
            {say(locale, "Notification centre", "مركز الإشعارات")}
          </h2>
          <p className="alan-queue-section-sub">
            {say(
              locale,
              "In-app approval alerts only. Dismissing or acknowledging never sends a message externally.",
              "تنبيهات الموافقات داخل التطبيق فقط. الاستبعاد أو التأكيد لا يرسل أي رسالة خارجياً.",
            )}
          </p>
        </div>
        <p
          className="alan-queue-count"
          data-notification-counts={`pending:${counts.pending},dismissed:${counts.dismissed},acknowledged:${counts.acknowledged}`}
        >
          {say(locale, "Waiting", "بانتظار")}: {counts.pending} · {say(locale, "Acknowledged", "مؤكدة")}: {counts.acknowledged} · {say(locale, "Dismissed", "مستبعدة")}: {counts.dismissed}
        </p>
      </div>

      <div className="alan-queue-delivery" data-delivery-mode={summary.mode}>
        <p>
          <strong>{say(locale, "Delivery mode", "وضع الإرسال")}:</strong>{" "}
          {summary.inAppOnly
            ? say(locale, "Staged in the app only", "داخل التطبيق فقط")
            : summary.mode}
        </p>
        <p data-quiet-hours={summary.quietHoursConfigured ? "configured" : "not_configured"}>
          {quietHoursMessage(summary, locale)}
        </p>
        <p data-digest={summary.digestConfigured ? "configured" : "not_configured"}>
          {digestMessage(summary, locale)}
        </p>
      </div>

      {loading ? (
        <LoadingBlock label={say(locale, "Loading notifications…", "جارٍ تحميل الإشعارات…")} />
      ) : error ? (
        <ErrorBlock error={error} locale={locale} onRetry={onRetry} />
      ) : items.length === 0 ? (
        <p className="alan-queue-empty" data-empty="notifications">
          {say(locale, "No notifications right now.", "لا توجد إشعارات الآن.")}
        </p>
      ) : (
        <ul className="alan-queue-list">
          {items.map((notification) => (
            <li
              key={notification.notification_id}
              className="alan-queue-card"
              data-notification-id={notification.notification_id}
              data-status={notification.status}
            >
              <h3 className="alan-queue-card-title">
                {say(locale, "Approval alert", "تنبيه موافقة")} · {notification.approval_id}
              </h3>
              <p className="alan-queue-card-sub">
                <span className="alan-queue-chip">{notificationStatusLabel(notification.status, locale)}</span>
                <span className="alan-queue-chip">{notification.channel}</span>
                <span>{formatTimestamp(notification.at, locale)}</span>
              </p>
              {notification.why_visible ? <p className="alan-queue-note">{notification.why_visible}</p> : null}
              <p className="alan-queue-hint">
                {notification.outbound_sent
                  ? say(locale, "External sending is not performed by this screen.", "هذه الشاشة لا ترسل خارجياً.")
                  : say(locale, "In-app only — nothing was sent externally.", "داخل التطبيق فقط — لم يُرسل شيء خارجياً.")}
              </p>
              <div className="alan-queue-actions">
                <button
                  type="button"
                  className="alan-queue-button"
                  data-action="acknowledge-notification"
                  disabled={busyKey === `notification:${notification.notification_id}` || !onAcknowledge}
                  onClick={() => onAcknowledge?.(notification.notification_id)}
                >
                  {say(locale, "Acknowledge", "تأكيد")}
                </button>
                <button
                  type="button"
                  className="alan-queue-button alan-queue-button-quiet"
                  data-action="dismiss-notification"
                  disabled={busyKey === `notification:${notification.notification_id}` || !onDismiss}
                  onClick={() => onDismiss?.(notification.notification_id)}
                >
                  {say(locale, "Dismiss", "استبعاد")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function CreateTaskForm({
  locale,
  onCreate,
  busy,
}: {
  locale: WorkQueueSurfaceProps["locale"];
  onCreate?: (input: CreateTaskInput) => void;
  busy?: boolean;
}): ReactElement {
  const [title, setTitle] = useState("");
  const [source, setSource] = useState("staff");
  const [ownerId, setOwnerId] = useState("");
  const [validation, setValidation] = useState<string | null>(null);

  const submit = (): void => {
    if (!title.trim() || !source.trim()) {
      setValidation(say(locale, "Add a title and source before creating a task.", "أضف عنواناً ومصدراً قبل إنشاء المهمة."));
      return;
    }
    setValidation(null);
    onCreate?.({
      title: title.trim(),
      source: source.trim(),
      ...(ownerId.trim() ? { owner_id: ownerId.trim() } : {}),
    });
    setTitle("");
    setOwnerId("");
  };

  return (
    <form
      className="alan-queue-form"
      aria-labelledby="alan-queue-create-task-title"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <h3 className="alan-queue-subtitle" id="alan-queue-create-task-title">
        {say(locale, "New task", "مهمة جديدة")}
      </h3>
      <p className="alan-queue-hint">
        {say(locale, "Only real details you enter are recorded; nothing is pre-filled.", "تُسجّل التفاصيل الحقيقية التي تدخلها فقط؛ لا شيء مُعبأ مسبقاً.")}
      </p>
      <div className="alan-queue-form-grid">
        <label className="alan-queue-field" htmlFor="alan-queue-task-title">
          <span>{say(locale, "Title", "العنوان")}</span>
          <input
            id="alan-queue-task-title"
            className="alan-queue-input"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            autoComplete="off"
          />
        </label>
        <label className="alan-queue-field" htmlFor="alan-queue-task-source">
          <span>{say(locale, "Source", "المصدر")}</span>
          <input
            id="alan-queue-task-source"
            className="alan-queue-input"
            value={source}
            onChange={(event) => setSource(event.target.value)}
            autoComplete="off"
          />
        </label>
        <label className="alan-queue-field" htmlFor="alan-queue-task-owner">
          <span>{say(locale, "Owner ID (optional)", "معرّف المسؤول (اختياري)")}</span>
          <input
            id="alan-queue-task-owner"
            className="alan-queue-input"
            value={ownerId}
            onChange={(event) => setOwnerId(event.target.value)}
            autoComplete="off"
          />
        </label>
      </div>
      {validation ? (
        <p className="alan-queue-warn" role="alert">
          {validation}
        </p>
      ) : null}
      <div className="alan-queue-actions">
        <button type="submit" className="alan-queue-button" disabled={busy === true || !onCreate}>
          {busy ? say(locale, "Saving…", "جارٍ الحفظ…") : say(locale, "Create task", "إنشاء مهمة")}
        </button>
      </div>
    </form>
  );
}

export function CreateHandoffForm({
  tasks,
  locale,
  onCreate,
  busy,
}: {
  tasks: WorkItem[];
  locale: WorkQueueSurfaceProps["locale"];
  onCreate?: (input: { item_id: string; to_owner_id: string; reason: string }) => void;
  busy?: boolean;
}): ReactElement {
  const active = tasks.filter((item) => item.status !== "DONE" && item.status !== "CANCELLED");
  const [itemId, setItemId] = useState(active[0]?.item_id ?? "");
  const [toOwner, setToOwner] = useState("");
  const [reason, setReason] = useState("");
  const [validation, setValidation] = useState<string | null>(null);
  const selected = active.some((item) => item.item_id === itemId) ? itemId : active[0]?.item_id ?? "";

  const submit = (): void => {
    if (!selected) {
      setValidation(say(locale, "Choose a task to hand off.", "اختر مهمة لتسليمها."));
      return;
    }
    if (!toOwner.trim()) {
      setValidation(say(locale, "Add the new owner for the handoff.", "أضف المسؤول الجديد للتسليم."));
      return;
    }
    const reasonError = reasonValidationError("handoff", reason, locale);
    if (reasonError) {
      setValidation(reasonError);
      return;
    }
    setValidation(null);
    onCreate?.({ item_id: selected, to_owner_id: toOwner.trim(), reason: reason.trim() });
    setToOwner("");
    setReason("");
  };

  return (
    <form
      className="alan-queue-form"
      aria-labelledby="alan-queue-handoff-form-title"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <h3 className="alan-queue-subtitle" id="alan-queue-handoff-form-title">
        {say(locale, "Hand off a task", "تسليم مهمة")}
      </h3>
      <div className="alan-queue-form-grid">
        <label className="alan-queue-field" htmlFor="alan-queue-handoff-item">
          <span>{say(locale, "Task", "المهمة")}</span>
          <select
            id="alan-queue-handoff-item"
            className="alan-queue-input"
            value={selected}
            onChange={(event) => setItemId(event.target.value)}
          >
            {active.length === 0 ? (
              <option value="">{say(locale, "No active tasks", "لا توجد مهام نشطة")}</option>
            ) : (
              active.map((item) => (
                <option key={item.item_id} value={item.item_id}>
                  {item.title}
                </option>
              ))
            )}
          </select>
        </label>
        <label className="alan-queue-field" htmlFor="alan-queue-handoff-owner">
          <span>{say(locale, "New owner ID", "معرّف المسؤول الجديد")}</span>
          <input
            id="alan-queue-handoff-owner"
            className="alan-queue-input"
            value={toOwner}
            onChange={(event) => setToOwner(event.target.value)}
            autoComplete="off"
          />
        </label>
      </div>
      <label className="alan-queue-field" htmlFor="alan-queue-handoff-reason">
        <span>{say(locale, "Reason", "السبب")}</span>
        <textarea
          id="alan-queue-handoff-reason"
          className="alan-queue-textarea"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          rows={2}
        />
      </label>
      {validation ? (
        <p className="alan-queue-warn" role="alert">
          {validation}
        </p>
      ) : null}
      <div className="alan-queue-actions">
        <button type="submit" className="alan-queue-button" disabled={busy === true || !onCreate}>
          {say(locale, "Record handoff", "تسجيل التسليم")}
        </button>
      </div>
    </form>
  );
}

export function WorkQueueSurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: WorkQueueSurfaceProps): ReactElement {
  const dir = direction(locale);
  const api = useMemo(
    () => createWorkQueueApi({ baseUrl, fetchImpl, readCsrf }),
    [baseUrl, fetchImpl, readCsrf],
  );

  const [tasks, setTasks] = useState<WorkItem[]>([]);
  const [tasksLoading, setTasksLoading] = useState(true);
  const [tasksError, setTasksError] = useState<unknown | null>(null);
  const [taskFilter, setTaskFilter] = useState<TaskFilter>("all");

  const [handoffs, setHandoffs] = useState<HandoffItem[]>([]);
  const [handoffsLoading, setHandoffsLoading] = useState(true);
  const [handoffsError, setHandoffsError] = useState<unknown | null>(null);

  const [decisions, setDecisions] = useState<DecisionItem[]>([]);
  const [decisionsLoading, setDecisionsLoading] = useState(true);
  const [decisionsError, setDecisionsError] = useState<unknown | null>(null);

  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [approvalCounts, setApprovalCounts] = useState<ApprovalsResponse["counts"] | undefined>(undefined);
  const [outboxRecords, setOutboxRecords] = useState<OutboxRecord[]>([]);
  const [approvalsLoading, setApprovalsLoading] = useState(true);
  const [approvalsError, setApprovalsError] = useState<unknown | null>(null);
  const [approvalFilter, setApprovalFilter] = useState<ApprovalFilter>("waiting");
  const [selectedApproval, setSelectedApproval] = useState<ApprovalItem | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<unknown | null>(null);
  const [partialApprovers, setPartialApprovers] = useState<Record<string, string[]>>({});
  const [reasons, setReasons] = useState<Record<string, string>>({});

  const [notifications, setNotifications] = useState<NotificationsResponse | null>(null);
  const [notificationsLoading, setNotificationsLoading] = useState(true);
  const [notificationsError, setNotificationsError] = useState<unknown | null>(null);

  const [tab, setTab] = useState<QueueTab>("tasks");
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [actionError, setActionError] = useState<unknown | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  const loadTasks = async (): Promise<void> => {
    setTasksLoading(true);
    setTasksError(null);
    try {
      const response = await api.listTasks();
      setTasks(Array.isArray(response.items) ? response.items : []);
    } catch (error) {
      setTasksError(error);
    } finally {
      setTasksLoading(false);
    }
  };

  const loadHandoffs = async (): Promise<void> => {
    setHandoffsLoading(true);
    setHandoffsError(null);
    try {
      const response = await api.listHandoffs();
      setHandoffs(Array.isArray(response.handoffs) ? response.handoffs : []);
    } catch (error) {
      setHandoffsError(error);
    } finally {
      setHandoffsLoading(false);
    }
  };

  const loadDecisions = async (): Promise<void> => {
    setDecisionsLoading(true);
    setDecisionsError(null);
    try {
      const response = await api.listDecisions();
      setDecisions(Array.isArray(response.decisions) ? response.decisions : []);
    } catch (error) {
      setDecisionsError(error);
    } finally {
      setDecisionsLoading(false);
    }
  };

  const loadApprovals = async (): Promise<void> => {
    setApprovalsLoading(true);
    setApprovalsError(null);
    try {
      const response = await api.listApprovals();
      setApprovals(Array.isArray(response.approvals) ? response.approvals : []);
      setApprovalCounts(response.counts);
      setOutboxRecords(Array.isArray(response.outbox_records) ? response.outbox_records : []);
    } catch (error) {
      setApprovalsError(error);
    } finally {
      setApprovalsLoading(false);
    }
  };

  const loadNotifications = async (): Promise<void> => {
    setNotificationsLoading(true);
    setNotificationsError(null);
    try {
      setNotifications(await api.listNotifications());
    } catch (error) {
      setNotificationsError(error);
    } finally {
      setNotificationsLoading(false);
    }
  };

  useEffect(() => {
    void loadTasks();
    void loadHandoffs();
    void loadDecisions();
    void loadApprovals();
    void loadNotifications();
    // Loads only on mount or when the injected API changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api]);

  const setReason = (approvalId: string, value: string): void => {
    setReasons((prev) => ({ ...prev, [approvalId]: value }));
  };

  const beginAction = (key: string): boolean => {
    if (busyKey) return false;
    setBusyKey(key);
    setActionError(null);
    setActionNotice(null);
    return true;
  };

  const handleApprove = async (approval: ApprovalItem): Promise<void> => {
    if (!beginAction(`approval:${approval.approval_id}`)) return;
    try {
      const response = await api.approveApproval(
        approval.approval_id,
        reasons[approval.approval_id]?.trim() ?? "",
        approval.content_hash,
      );
      const updated: ApprovalItem = response;
      setApprovals((prev) =>
        prev.map((entry) => (entry.approval_id === updated.approval_id ? updated : entry)),
      );
      setSelectedApproval((prev) =>
        prev && prev.approval_id === updated.approval_id ? updated : prev,
      );
      if (updated.status === "PENDING_HUMAN_APPROVAL") {
        if (requiresDualControl(updated)) {
          setPartialApprovers((prev) => {
            const existing = prev[updated.approval_id] ?? [];
            if (existing.includes(actor.actorId)) return prev;
            return { ...prev, [updated.approval_id]: [...existing, actor.actorId] };
          });
        }
        setActionNotice(
          response.message ??
            say(
              locale,
              "Your approval was recorded, but a second different named approver is still needed. Nothing has run yet.",
              "تم تسجيل موافقتك، لكن لا يزال مطلوباً مفوّض ثانٍ مختلف محدد بالاسم. لم يُنفّذ شيء بعد.",
            ),
        );
      } else {
        setPartialApprovers((prev) => {
          const next = { ...prev };
          delete next[updated.approval_id];
          return next;
        });
        setActionNotice(
          response.message ??
            say(
              locale,
              "The action is approved. It has not been executed yet; use the run action explicitly.",
              "تمت الموافقة على الإجراء. لم يُنفّذ بعد؛ استخدم زر التنفيذ صراحة.",
            ),
        );
      }
      setReasons((prev) => ({ ...prev, [approval.approval_id]: "" }));
      await Promise.all([loadApprovals(), loadTasks(), loadDecisions()]);
    } catch (error) {
      setActionError(error);
      await Promise.all([loadApprovals(), loadTasks()]);
    } finally {
      setBusyKey(null);
    }
  };

  const handleReject = async (approval: ApprovalItem): Promise<void> => {
    const reason = reasons[approval.approval_id] ?? "";
    const validation = reasonValidationError("reject", reason, locale);
    if (validation) {
      setActionError(new Error(validation));
      return;
    }
    if (!beginAction(`approval:${approval.approval_id}`)) return;
    try {
      const response = await api.rejectApproval(approval.approval_id, reason.trim());
      setApprovals((prev) =>
        prev.map((entry) => (entry.approval_id === response.approval_id ? response : entry)),
      );
      setSelectedApproval((prev) =>
        prev && prev.approval_id === response.approval_id ? response : prev,
      );
      setActionNotice(
        response.message ??
          say(locale, "The action is rejected. Nothing was sent or changed.", "تم رفض الإجراء. لم يُرسل أو يُغيّر شيء."),
      );
      setReasons((prev) => ({ ...prev, [approval.approval_id]: "" }));
      await Promise.all([loadApprovals(), loadTasks(), loadDecisions()]);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRequestChanges = async (approval: ApprovalItem): Promise<void> => {
    const reason = reasons[approval.approval_id] ?? "";
    const validation = reasonValidationError("request-changes", reason, locale);
    if (validation) {
      setActionError(new Error(validation));
      return;
    }
    if (!beginAction(`approval:${approval.approval_id}`)) return;
    try {
      const response = await api.requestChanges(approval.approval_id, reason.trim());
      setApprovals((prev) =>
        prev.map((entry) => (entry.approval_id === response.approval_id ? response : entry)),
      );
      setSelectedApproval((prev) =>
        prev && prev.approval_id === response.approval_id ? response : prev,
      );
      setActionNotice(
        response.message ??
          say(locale, "Changes were requested. Nothing was sent or changed.", "طُلبت التغييرات. لم يُرسل أو يُغيّر شيء."),
      );
      setReasons((prev) => ({ ...prev, [approval.approval_id]: "" }));
      await Promise.all([loadApprovals(), loadTasks()]);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyKey(null);
    }
  };

  const handleExecute = async (approval: ApprovalItem): Promise<void> => {
    if (!beginAction(`approval:${approval.approval_id}`)) return;
    try {
      const response = await api.executeApproval(approval.approval_id);
      setActionNotice(
        response.replayed
          ? say(
              locale,
              "This action had already completed. The earlier result is shown and nothing ran again.",
              "اكتمل هذا الإجراء سابقاً. تُعرض النتيجة السابقة ولم يُنفّذ شيء مجدداً.",
            )
          : response.message ??
              say(locale, "The approved action ran through the replay-safe outbox.", "نُفّذ الإجراء المعتمد عبر صندوق الإرسال الآمن."),
      );
      await Promise.all([loadApprovals(), loadTasks(), loadDecisions()]);
    } catch (error) {
      setActionError(error);
      await Promise.all([loadApprovals(), loadTasks()]);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRetry = async (approval: ApprovalItem): Promise<void> => {
    if (!beginAction(`approval:${approval.approval_id}`)) return;
    try {
      const response = await api.retryApproval(approval.approval_id);
      setActionNotice(
        response.message ??
          say(locale, "The retry completed through the replay-safe outbox.", "اكتملت إعادة المحاولة عبر صندوق الإرسال الآمن."),
      );
      await Promise.all([loadApprovals(), loadTasks(), loadDecisions()]);
    } catch (error) {
      setActionError(error);
      await Promise.all([loadApprovals(), loadTasks()]);
    } finally {
      setBusyKey(null);
    }
  };

  const handleSelectApproval = async (approval: ApprovalItem): Promise<void> => {
    setSelectedApproval(approval);
    setDetailLoading(true);
    setDetailError(null);
    try {
      const detail = await api.getApproval(approval.approval_id);
      setSelectedApproval(detail);
    } catch (error) {
      setDetailError(error);
    } finally {
      setDetailLoading(false);
    }
  };

  const handleCompleteTask = async (item: WorkItem): Promise<void> => {
    if (!beginAction(`task:${item.item_id}`)) return;
    try {
      const updated = await api.completeTask(item.item_id, {});
      setTasks((prev) =>
        prev.map((entry) => (entry.item_id === updated.item_id ? updated : entry)),
      );
      setActionNotice(
        say(
          locale,
          "Task completed after verified Gate approval and outbox execution.",
          "اكتملت المهمة بعد التحقق من موافقة البوابة وتنفيذ صندوق الإرسال.",
        ),
      );
      await Promise.all([loadTasks(), loadDecisions(), loadApprovals()]);
    } catch (error) {
      setActionError(error);
      await Promise.all([loadTasks(), loadApprovals()]);
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateTask = async (input: CreateTaskInput): Promise<void> => {
    if (!beginAction("create-task")) return;
    try {
      await api.createTask(input);
      setActionNotice(
        say(locale, "Task created in the shared work queue.", "أُنشئت المهمة في قائمة العمل المشتركة."),
      );
      await Promise.all([loadTasks(), loadDecisions()]);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateHandoff = async (input: {
    item_id: string;
    to_owner_id: string;
    reason: string;
  }): Promise<void> => {
    if (!beginAction("create-handoff")) return;
    try {
      await api.createHandoff(input);
      setActionNotice(
        say(locale, "Handoff recorded with its reason.", "سُجّل التسليم مع سببه."),
      );
      await Promise.all([loadTasks(), loadHandoffs(), loadDecisions()]);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyKey(null);
    }
  };

  const handleNotificationAction = async (
    notificationId: string,
    action: "dismiss" | "acknowledge",
  ): Promise<void> => {
    if (!beginAction(`notification:${notificationId}`)) return;
    try {
      const response =
        action === "dismiss"
          ? await api.dismissNotification(notificationId)
          : await api.acknowledgeNotification(notificationId);
      setActionNotice(
        response.message ??
          (action === "dismiss"
            ? say(locale, "Notification dismissed in the app. Nothing was sent externally.", "استُبعد الإشعار في التطبيق. لم يُرسل شيء خارجياً.")
            : say(locale, "Notification acknowledged in the app. Nothing was sent externally.", "أُكّد الإشعار في التطبيق. لم يُرسل شيء خارجياً.")),
      );
      await loadNotifications();
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyKey(null);
    }
  };

  const reloadAll = (): void => {
    void loadTasks();
    void loadHandoffs();
    void loadDecisions();
    void loadApprovals();
    void loadNotifications();
  };

  return (
    <section
      className="alan-queue"
      lang={locale}
      dir={dir}
      data-locale={locale}
      data-dir={dir}
      aria-labelledby="alan-queue-title"
    >
      <header className="alan-queue-head">
        <div>
          <p className="alan-queue-eyebrow">{say(locale, "Work Queue & Approvals", "قائمة العمل والموافقات")}</p>
          <h1 className="alan-queue-title" id="alan-queue-title">
            {say(locale, "Shared work, approvals and notifications", "العمل المشترك والموافقات والإشعارات")}
          </h1>
          <p className="alan-queue-sub">
            {say(
              locale,
              "Alan reads and proposes; named people decide. Every completion is backed by real Gate and outbox records.",
              "يقرأ آلان ويقترح؛ والأشخاص المحددون بالاسم يقررون. كل إكمال مدعوم بسجلات حقيقية للبوابة وصندوق الإرسال.",
            )}
          </p>
        </div>
        <button type="button" className="alan-queue-button alan-queue-button-quiet" onClick={reloadAll}>
          {say(locale, "Refresh", "تحديث")}
        </button>
      </header>

      <div className="alan-queue-banner" role="status" aria-live="polite" data-notice={actionNotice ? "present" : "none"}>
        {actionNotice}
      </div>
      {actionError ? <ErrorBlock error={actionError} locale={locale} /> : null}

      <div className="alan-queue-tablist" role="tablist" aria-label={say(locale, "Work queue sections", "أقسام قائمة العمل")}>
        {QUEUE_TABS.map((entry) => (
          <button
            key={entry}
            type="button"
            role="tab"
            aria-selected={tab === entry}
            className={tab === entry ? "alan-queue-tab alan-queue-tab-active" : "alan-queue-tab"}
            data-queue-tab={entry}
            aria-controls={`alan-queue-panel-${entry}`}
            onClick={() => setTab(entry)}
          >
            {queueTabLabel(entry, locale)}
          </button>
        ))}
      </div>

      <div id="alan-queue-panel-tasks" role="tabpanel" aria-labelledby="alan-queue-tasks-title" hidden={tab !== "tasks"}>
        <TasksSection
          items={tasks}
          locale={locale}
          actorId={actor.actorId}
          filter={taskFilter}
          onFilterChange={setTaskFilter}
          approvals={approvals}
          outboxRecords={outboxRecords}
          onComplete={(item) => void handleCompleteTask(item)}
          busyKey={busyKey}
          loading={tasksLoading}
          error={tasksError}
          onRetry={() => void loadTasks()}
        />
        <div className="alan-queue-forms">
          <CreateTaskForm locale={locale} onCreate={(input) => void handleCreateTask(input)} busy={busyKey === "create-task"} />
          <CreateHandoffForm
            tasks={tasks}
            locale={locale}
            onCreate={(input) => void handleCreateHandoff(input)}
            busy={busyKey === "create-handoff"}
          />
        </div>
      </div>

      <div id="alan-queue-panel-handoffs" role="tabpanel" aria-labelledby="alan-queue-handoffs-title" hidden={tab !== "handoffs"}>
        <HandoffsSection
          handoffs={handoffs}
          locale={locale}
          loading={handoffsLoading}
          error={handoffsError}
          onRetry={() => void loadHandoffs()}
        />
      </div>

      <div id="alan-queue-panel-decisions" role="tabpanel" aria-labelledby="alan-queue-decisions-title" hidden={tab !== "decisions"}>
        <DecisionLogSection
          decisions={decisions}
          locale={locale}
          loading={decisionsLoading}
          error={decisionsError}
          onRetry={() => void loadDecisions()}
        />
      </div>

      <ApprovalsSection
        approvals={approvals}
        counts={approvalCounts}
        outboxRecords={outboxRecords}
        locale={locale}
        actorId={actor.actorId}
        partialApprovers={partialApprovers}
        filter={approvalFilter}
        onFilterChange={setApprovalFilter}
        onSelect={(approval) => void handleSelectApproval(approval)}
        reasonFor={(id) => reasons[id] ?? ""}
        onReasonChange={setReason}
        onApprove={(approval) => void handleApprove(approval)}
        onReject={(approval) => void handleReject(approval)}
        onRequestChanges={(approval) => void handleRequestChanges(approval)}
        onExecute={(approval) => void handleExecute(approval)}
        onRetry={(approval) => void handleRetry(approval)}
        busyKey={busyKey}
        loading={approvalsLoading}
        error={approvalsError}
        onRetryLoad={() => void loadApprovals()}
      />

      {selectedApproval ? (
        <section className="alan-queue-section" aria-labelledby="alan-queue-detail-title" data-section="approval-detail">
          <h2 className="alan-queue-section-title" id="alan-queue-detail-title">
            {say(locale, "Approval details", "تفاصيل الموافقة")}
          </h2>
          {detailLoading ? (
            <LoadingBlock label={say(locale, "Loading approval detail…", "جارٍ تحميل تفاصيل الموافقة…")} />
          ) : null}
          {detailError ? <ErrorBlock error={detailError} locale={locale} /> : null}
          <ApprovalCard
            approval={selectedApproval}
            locale={locale}
            actorId={actor.actorId}
            outboxRecords={outboxRecords}
            partialApprovers={partialApprovers}
            reason={reasons[selectedApproval.approval_id] ?? ""}
            onReasonChange={(value) => setReason(selectedApproval.approval_id, value)}
            onApprove={(approval) => void handleApprove(approval)}
            onReject={(approval) => void handleReject(approval)}
            onRequestChanges={(approval) => void handleRequestChanges(approval)}
            onExecute={(approval) => void handleExecute(approval)}
            onRetry={(approval) => void handleRetry(approval)}
            busy={busyKey === `approval:${selectedApproval.approval_id}`}
          />
        </section>
      ) : null}

      <NotificationsSection
        response={notifications}
        locale={locale}
        onDismiss={(id) => void handleNotificationAction(id, "dismiss")}
        onAcknowledge={(id) => void handleNotificationAction(id, "acknowledge")}
        busyKey={busyKey}
        loading={notificationsLoading}
        error={notificationsError}
        onRetry={() => void loadNotifications()}
      />
    </section>
  );
}
