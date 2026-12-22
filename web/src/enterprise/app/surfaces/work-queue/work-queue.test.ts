import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import {
  CSRF_HEADER_NAME,
  createWorkQueueApi,
  isRefusalError,
  queueErrorCode,
  queueErrorText,
} from "./api";
import {
  approvalStatusLabel,
  classifyTaskLane,
  completionProofMessage,
  deliveryStateSummary,
  digestMessage,
  distinctApproverIds,
  dualControlMessage,
  dualControlState,
  evaluateCompletionProof,
  filterApprovals,
  filterTasks,
  outboxRetryable,
  quietHoursMessage,
  reasonValidationError,
  requiresDualControl,
  slaInfo,
  taskStatusLabel,
} from "./model";
import {
  ApprovalCard,
  ApprovalsSection,
  CreateHandoffForm,
  CreateTaskForm,
  DecisionLogSection,
  ErrorBlock,
  HandoffsSection,
  NotificationsSection,
  TaskCard,
  TasksSection,
  WorkQueueSurface,
} from "./WorkQueueSurface";
import type {
  ApprovalItem,
  NotificationsResponse,
  OutboxRecord,
  SessionActor,
  WorkItem,
} from "./types";

const noop = (): void => {};

const actor: SessionActor = {
  actorId: "syn-actor-principal",
  actorType: "staff",
  groupId: "syn-group-001",
  schoolId: "syn-school-001",
  roles: ["principal"],
  scopes: ["read:school"],
};

interface Recorded {
  url: string;
  method: string;
  headers: Record<string, string>;
  body?: string;
  credentials?: RequestCredentials;
}

function mockFetch(
  handler: (req: Recorded) => { status: number; body: unknown },
): { fetchImpl: (input: string, init?: RequestInit) => Promise<Response>; calls: Recorded[] } {
  const calls: Recorded[] = [];
  const fetchImpl = async (input: string, init?: RequestInit): Promise<Response> => {
    const headers: Record<string, string> = {};
    const raw = init?.headers;
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      for (const [key, value] of Object.entries(raw)) {
        if (typeof value === "string") headers[key] = value;
      }
    }
    const req: Recorded = {
      url: input,
      method: init?.method ?? "GET",
      headers,
      ...(typeof init?.body === "string" ? { body: init.body } : {}),
      ...(init?.credentials ? { credentials: init.credentials } : {}),
    };
    calls.push(req);
    const reply = handler(req);
    return {
      ok: reply.status >= 200 && reply.status < 300,
      status: reply.status,
      json: async () => reply.body,
    } as unknown as Response;
  };
  return { fetchImpl, calls };
}

function header(req: Recorded, name: string): string | undefined {
  const target = name.toLowerCase();
  for (const [key, value] of Object.entries(req.headers)) {
    if (key.toLowerCase() === target) return value;
  }
  return undefined;
}

function text(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/&#39;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();
}

function render<P extends object>(
  component: (props: P) => ReactElement,
  props: P,
): string {
  return renderToStaticMarkup(createElement(component, props));
}

function task(overrides: Partial<WorkItem> = {}): WorkItem {
  return {
    item_id: "wrk_0001",
    title: "Follow up on staged attendance notice",
    source: "alan.attendance",
    owner_id: "syn-actor-teacher",
    status: "OPEN",
    due_at: "2026-12-20T10:00:00+00:00",
    evidence_refs: ["evd-001"],
    approval_id: null,
    requires_gate: false,
    created_at: "2026-12-18T08:00:00+00:00",
    updated_at: "2026-12-18T08:00:00+00:00",
    decision_log: [],
    overdue: false,
    sla_status: "ON_TRACK",
    sla_escalation: null,
    ...overrides,
  };
}

function approval(overrides: Partial<ApprovalItem> = {}): ApprovalItem {
  return {
    approval_id: "apr_0001",
    status: "PENDING_HUMAN_APPROVAL",
    action_type: "SEND_PARENT_NOTIFICATION",
    action_type_label: "Parent notification",
    action_class: "EXTERNAL_SEND",
    action_class_label: "Sends a message after approval",
    autonomy_level: "L3",
    autonomy_label: "Acts only after a named staff member approves",
    title: "Attendance notice to family",
    rationale: "Prepared from staged attendance evidence.",
    destination: "external://whatsapp",
    destination_label: "Approved WhatsApp channel",
    channel: "whatsapp",
    channel_label: "WhatsApp",
    audience: "Family of student syn-stu-001",
    subject: "Attendance follow-up",
    body: "Please review the attendance summary.",
    prepared_by: "syn-actor-teacher",
    required_approver_roles: ["Principal"],
    created_at: "2026-12-18T08:00:00+00:00",
    expires_at: "2026-12-18T12:00:00+00:00",
    decided_at: null,
    decision_reason: "",
    evidence_count: 1,
    evidence_ids: ["evd-001"],
    linked_investigations: ["inv_001"],
    risk_notes: ["Parent contact is approval-gated."],
    recommendation: "Review before sending.",
    preview_only: true,
    deferred: false,
    origin: "attendance",
    origin_label: "Attendance review",
    why_this: "Staged attendance evidence needs a named decision.",
    outcome: "awaiting_decision",
    outcome_label: "Waiting for a decision",
    next_step: "A named approver decides.",
    rework_prompt: "",
    ...overrides,
  };
}

function outbox(overrides: Partial<OutboxRecord> = {}): OutboxRecord {
  return {
    id: "out_0001",
    approval_id: "apr_0001",
    action_type: "SEND_PARENT_NOTIFICATION",
    action_class: "EXTERNAL_SEND",
    idempotency_key: "idem-001",
    status: "SUCCEEDED",
    attempts: 1,
    max_attempts: 3,
    result: { replayed: false },
    ...overrides,
  };
}

describe("work queue API client", () => {
  it("lists tasks with query filters and cookie credentials", async () => {
    const { fetchImpl, calls } = mockFetch(() => ({
      status: 200,
      body: { items: [task()], count: 1 },
    }));
    const api = createWorkQueueApi({ fetchImpl, readCsrf: () => "csrf-token-123" });

    const result = await api.listTasks({ status: "OPEN", ownerId: "syn-actor-teacher" });

    expect(result.count).toBe(1);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(
      "/api/enterprise/v1/work-queue/tasks?status=OPEN&owner_id=syn-actor-teacher",
    );
    expect(calls[0].method).toBe("GET");
    expect(calls[0].credentials).toBe("include");
    expect(header(calls[0], CSRF_HEADER_NAME)).toBeUndefined();
  });

  it("uses injected baseUrl and reads handoffs, decisions, approvals, notifications", async () => {
    const { fetchImpl, calls } = mockFetch((req) => {
      if (req.url.endsWith("/work-queue/handoffs")) {
        return { status: 200, body: { handoffs: [], count: 0 } };
      }
      if (req.url.endsWith("/work-queue/decisions")) {
        return { status: 200, body: { decisions: [], count: 0 } };
      }
      if (req.url.endsWith("/approvals")) {
        return {
          status: 200,
          body: {
            approvals: [approval()],
            counts: { pending: 1, deferred: 0, approved: 0, rejected: 0 },
            outbox_records: [],
          },
        };
      }
      return {
        status: 200,
        body: {
          notifications: [],
          counts: { pending: 0, dismissed: 0, acknowledged: 0 },
          delivery_mode: "staged_in_app",
        },
      };
    });
    const api = createWorkQueueApi({ baseUrl: "/custom/api/", fetchImpl });

    await api.listHandoffs();
    await api.listDecisions();
    const approvals = await api.listApprovals();
    const notifications = await api.listNotifications();

    expect(calls.map((call) => call.url)).toEqual([
      "/custom/api/work-queue/handoffs",
      "/custom/api/work-queue/decisions",
      "/custom/api/approvals",
      "/custom/api/notifications",
    ]);
    expect(approvals.approvals[0].approval_id).toBe("apr_0001");
    expect(notifications.delivery_mode).toBe("staged_in_app");
  });

  it("sends CSRF header and credentials on mutations, and never auto-executes", async () => {
    const { fetchImpl, calls } = mockFetch((req) => {
      if (req.url.endsWith("/complete")) {
        return { status: 200, body: task({ status: "DONE" }) };
      }
      if (req.url.includes("/approvals/")) {
        return { status: 200, body: approval({ status: "APPROVED" }) };
      }
      return { status: 201, body: task() };
    });
    const api = createWorkQueueApi({ fetchImpl, readCsrf: () => "csrf-token-123" });

    await api.createTask({ title: "Check roster", source: "staff" });
    await api.completeTask("wrk_0001", { note: "done" });
    await api.approveApproval("apr_0001", "Looks right");
    await api.rejectApproval("apr_0001", "Needs a fixed recipient");
    await api.requestChanges("apr_0001", "Add evidence");
    await api.executeApproval("apr_0001");
    await api.retryApproval("apr_0001");
    await api.dismissNotification("ntf-apr_0001");
    await api.acknowledgeNotification("ntf-apr_0001");

    expect(calls).toHaveLength(9);
    for (const call of calls) {
      expect(call.method).toBe("POST");
      expect(call.credentials).toBe("include");
      expect(header(call, CSRF_HEADER_NAME)).toBe("csrf-token-123");
    }
    expect(calls.map((call) => call.url)).toEqual([
      "/api/enterprise/v1/work-queue/tasks",
      "/api/enterprise/v1/work-queue/tasks/wrk_0001/complete",
      "/api/enterprise/v1/approvals/apr_0001/approve",
      "/api/enterprise/v1/approvals/apr_0001/reject",
      "/api/enterprise/v1/approvals/apr_0001/request-changes",
      "/api/enterprise/v1/approvals/apr_0001/execute",
      "/api/enterprise/v1/approvals/apr_0001/retry",
      "/api/enterprise/v1/notifications/ntf-apr_0001/dismiss",
      "/api/enterprise/v1/notifications/ntf-apr_0001/acknowledge",
    ]);
    expect(JSON.parse(calls[0].body ?? "{}")).toEqual({ title: "Check roster", source: "staff" });
    expect(JSON.parse(calls[1].body ?? "{}")).toEqual({ note: "done" });
    expect(JSON.parse(calls[2].body ?? "{}")).toEqual({ reason: "Looks right" });
    expect(JSON.parse(calls[3].body ?? "{}")).toEqual({ reason: "Needs a fixed recipient" });
    expect(JSON.parse(calls[4].body ?? "{}")).toEqual({ reason: "Add evidence" });
    expect(JSON.parse(calls[5].body ?? "{}")).toEqual({});
    expect(JSON.parse(calls[6].body ?? "{}")).toEqual({});
  });

  it("does not send CSRF header when no token is available", async () => {
    const { fetchImpl, calls } = mockFetch(() => ({
      status: 201,
      body: task(),
    }));
    const api = createWorkQueueApi({ fetchImpl, readCsrf: () => null });
    await api.createTask({ title: "Check roster", source: "staff" });
    expect(header(calls[0], CSRF_HEADER_NAME)).toBeUndefined();
    expect(calls[0].credentials).toBe("include");
  });

  it("guards stageApproval against protected tenant/actor payload keys without network", async () => {
    const { fetchImpl, calls } = mockFetch(() => ({ status: 201, body: approval() }));
    const api = createWorkQueueApi({ fetchImpl });
    await expect(
      api.stageApproval({
        action_type: "SEND_PARENT_NOTIFICATION",
        action_class: "EXTERNAL_SEND",
        autonomy_level: "L3",
        payload: { school_id: "other-school" },
        destination: "external://whatsapp",
        idempotency_key: "idem-1",
      }),
    ).rejects.toMatchObject({ code: "UNTRUSTED_CONTEXT" });
    expect(calls).toHaveLength(0);
  });

  it("normalises API errors and refusals into plain language, never a bare code", async () => {
    const blocked = mockFetch(() => ({
      status: 409,
      body: {
        detail: {
          code: "OUTCOME_UNVERIFIED",
          message: "Completion needs a successful outbox execution for the approved action. Nothing was changed.",
        },
      },
    }));
    const blockedApi = createWorkQueueApi({ fetchImpl: blocked.fetchImpl });
    let caught: unknown;
    try {
      await blockedApi.completeTask("wrk_0001", {});
    } catch (error) {
      caught = error;
    }
    expect(queueErrorCode(caught)).toBe("OUTCOME_UNVERIFIED");
    const blockedText = queueErrorText(caught, "en");
    expect(blockedText).not.toBe("OUTCOME_UNVERIFIED");
    expect(blockedText.length).toBeGreaterThan(10);
    expect(blockedText.toLowerCase()).not.toMatch(/^[a-z0-9_]+$/);

    const refused = mockFetch(() => ({
      status: 403,
      body: { status: "refused", code: "NO_EVIDENCE", message: "NO_EVIDENCE" },
    }));
    const refusedApi = createWorkQueueApi({ fetchImpl: refused.fetchImpl });
    let refusal: unknown;
    try {
      await refusedApi.listTasks();
    } catch (error) {
      refusal = error;
    }
    expect(isRefusalError(refusal)).toBe(true);
    const refusalText = queueErrorText(refusal, "en");
    expect(refusalText).not.toBe("NO_EVIDENCE");
    expect(refusalText.length).toBeGreaterThan(10);
    const refusalArabic = queueErrorText(refusal, "ar");
    expect(refusalArabic).not.toBe("NO_EVIDENCE");
    expect(refusalArabic.length).toBeGreaterThan(10);
  });
});

describe("work queue model helpers", () => {
  it("filters tasks by tab and actor deterministically", () => {
    const items = [
      task({ item_id: "a", status: "OPEN", owner_id: actor.actorId }),
      task({ item_id: "b", status: "WAITING_APPROVAL", owner_id: "syn-actor-teacher" }),
      task({ item_id: "c", status: "BLOCKED" }),
      task({ item_id: "d", status: "DONE" }),
      task({ item_id: "e", status: "IN_PROGRESS", owner_id: actor.actorId }),
    ];
    expect(filterTasks(items, "all", actor.actorId).map((i) => i.item_id)).toEqual([
      "a", "b", "c", "d", "e",
    ]);
    expect(filterTasks(items, "open", actor.actorId).map((i) => i.item_id)).toEqual([
      "a", "b", "c", "e",
    ]);
    expect(filterTasks(items, "mine", actor.actorId).map((i) => i.item_id)).toEqual(["a", "e"]);
    expect(filterTasks(items, "waiting", actor.actorId).map((i) => i.item_id)).toEqual(["b"]);
    expect(filterTasks(items, "blocked", actor.actorId).map((i) => i.item_id)).toEqual(["c"]);
    expect(filterTasks(items, "done", actor.actorId).map((i) => i.item_id)).toEqual(["d"]);
  });

  it("classifies task lanes and computes SLA status", () => {
    expect(classifyTaskLane(task({ source: "alan.attendance" }))).toBe("agent");
    expect(classifyTaskLane(task({ source: "routine.attendance" }))).toBe("routine");
    expect(classifyTaskLane(task({ status: "WAITING_APPROVAL" }))).toBe("waiting");
    expect(
      classifyTaskLane(
        task({
          source: "staff",
          decision_log: [
            { sequence: 1, at: "2026-12-18T08:00:00Z", actor_id: actor.actorId, event: "handoff", note: "moved", approval_id: null, outbox_id: null, outcome_ref: null },
          ],
        }),
      ),
    ).toBe("handoff");

    const onTrack = slaInfo(task({ due_at: "2026-12-20T10:00:00+00:00" }), Date.parse("2026-12-18T10:00:00+00:00"));
    expect(onTrack.status).toBe("ON_TRACK");
    const overdue = slaInfo(task({ overdue: true, sla_escalation: "OVERDUE_NEEDS_LEADERSHIP" }));
    expect(overdue.status).toBe("OVERDUE");
    expect(overdue.escalation).toBe("OVERDUE_NEEDS_LEADERSHIP");
    expect(slaInfo(task({ status: "DONE" })).status).toBe("CLOSED");
  });

  it("requires Gate + outbox proof before a gated task can complete", () => {
    const gated = task({ requires_gate: true, approval_id: "apr_0001", status: "WAITING_APPROVAL" });
    expect(evaluateCompletionProof(gated, [], []).code).toBe("APPROVAL_MISSING");
    expect(evaluateCompletionProof(gated, [approval()], []).code).toBe("WAITING_APPROVAL");
    expect(
      evaluateCompletionProof(gated, [approval({ status: "REJECTED" })], []).code,
    ).toBe("APPROVAL_REJECTED");
    expect(
      evaluateCompletionProof(gated, [approval({ status: "APPROVED" })], []).code,
    ).toBe("OUTBOX_PENDING");
    expect(
      evaluateCompletionProof(
        gated,
        [approval({ status: "APPROVED" })],
        [outbox({ status: "FAILED", attempts: 1, max_attempts: 3 })],
      ).code,
    ).toBe("OUTBOX_FAILED");
    expect(
      evaluateCompletionProof(
        gated,
        [approval({ status: "APPROVED" })],
        [outbox({ status: "DEAD_LETTER" })],
      ).code,
    ).toBe("OUTBOX_DEAD_LETTER");
    const ready = evaluateCompletionProof(
      gated,
      [approval({ status: "APPROVED" })],
      [outbox({ status: "SUCCEEDED" })],
    );
    expect(ready.canComplete).toBe(true);
    expect(ready.code).toBe("READY");
    expect(ready.outboxId).toBe("out_0001");

    const plain = evaluateCompletionProof(task({ requires_gate: false, approval_id: null }), [], []);
    expect(plain.canComplete).toBe(true);
    expect(plain.code).toBe("NO_PROOF_REQUIRED");

    const closed = evaluateCompletionProof(task({ status: "DONE", requires_gate: true, approval_id: "apr_0001" }), [approval({ status: "APPROVED" })], [outbox()]);
    expect(closed.canComplete).toBe(false);
    expect(closed.code).toBe("CLOSED");
    expect(completionProofMessage(ready, "en")).toMatch(/approved and completed/i);
    expect(completionProofMessage(ready, "ar")).not.toBe(completionProofMessage(ready, "en"));
  });

  it("models dual-control L5 with two distinct approvers and never fakes a second", () => {
    const l5 = approval({ autonomy_level: "L5", action_class: "HIGH_STAKES", requires_dual_approval: true });
    expect(requiresDualControl(l5)).toBe(true);
    expect(requiresDualControl(approval())).toBe(false);

    const fresh = dualControlState(l5, actor.actorId);
    expect(fresh.required).toBe(true);
    expect(fresh.requiredCount).toBe(2);
    expect(fresh.remaining).toBe(2);
    expect(fresh.status).toBe("NEEDS_TWO");
    expect(fresh.canApprove).toBe(true);

    const one = dualControlState(l5, actor.actorId, [actor.actorId]);
    expect(one.approvedCount).toBe(1);
    expect(one.remaining).toBe(1);
    expect(one.status).toBe("ONE_RECORDED");
    expect(one.actorAlreadyApproved).toBe(true);
    expect(one.canApprove).toBe(false);
    expect(dualControlMessage(one, "en")).toMatch(/second different named approver/i);

    const duplicate = dualControlState(l5, "syn-actor-nurse", ["syn-actor-principal", "syn-actor-principal"]);
    expect(duplicate.approvedCount).toBe(1);
    expect(duplicate.status).toBe("ONE_RECORDED");
    expect(duplicate.remaining).toBe(1);

    const two = dualControlState(l5, "syn-actor-nurse", ["syn-actor-principal", "syn-actor-nurse"]);
    expect(two.status).toBe("COMPLETE");
    expect(two.remaining).toBe(0);
    expect(two.canApprove).toBe(false);
    expect(distinctApproverIds(["a", "a", "b", ""])).toEqual(["a", "b"]);

    const approvedL5 = dualControlState(approval({ ...l5, status: "APPROVED" }), actor.actorId);
    expect(approvedL5.status).toBe("COMPLETE");
  });

  it("computes outbox retry eligibility and filters approvals", () => {
    expect(outboxRetryable("FAILED")).toBe(true);
    expect(outboxRetryable("DEAD_LETTER")).toBe(false);
    expect(outboxRetryable("SUCCEEDED")).toBe(false);
    expect(outboxRetryable("RUNNING")).toBe(false);
    const list = [approval(), approval({ approval_id: "apr_0002", status: "APPROVED" })];
    expect(filterApprovals(list, "waiting").map((i) => i.approval_id)).toEqual(["apr_0001"]);
    expect(filterApprovals(list, "decided").map((i) => i.approval_id)).toEqual(["apr_0002"]);
    expect(filterApprovals(list, "all")).toHaveLength(2);
  });

  it("describes notifications, quiet hours and digest honestly", () => {
    const defaultResponse: NotificationsResponse = {
      notifications: [],
      counts: { pending: 0, dismissed: 0, acknowledged: 0 },
      delivery_mode: "staged_in_app",
    };
    const fallback = deliveryStateSummary(defaultResponse);
    expect(fallback.inAppOnly).toBe(true);
    expect(fallback.quietHoursConfigured).toBe(false);
    expect(quietHoursMessage(fallback, "en")).toMatch(/in-app/i);
    expect(digestMessage(fallback, "en")).toMatch(/No email/i);
    expect(digestMessage(fallback, "ar")).not.toBe(digestMessage(fallback, "en"));

    const configured = deliveryStateSummary({
      delivery_mode: "staged_in_app",
      quiet_hours: { active: true, start: "20:00", end: "07:00", timezone: "Asia/Dubai" },
      digest: { scheduled: true, next_at: "2026-12-19T06:00:00Z", channel: "email" },
    });
    expect(configured.quietHoursConfigured).toBe(true);
    expect(configured.quietHoursActive).toBe(true);
    expect(configured.quietHoursRange).toContain("20:00–07:00");
    expect(quietHoursMessage(configured, "en")).toMatch(/active/i);
    expect(configured.digestConfigured).toBe(true);
    expect(digestMessage(configured, "en")).toContain("email");
  });

  it("validates reasons and localises labels", () => {
    expect(reasonValidationError("reject", "", "en")).toMatch(/short reason/i);
    expect(reasonValidationError("reject", "not accurate", "en")).toBeNull();
    expect(reasonValidationError("request-changes", "  ", "ar")).not.toBeNull();
    expect(taskStatusLabel("WAITING_APPROVAL", "ar")).not.toBe(taskStatusLabel("WAITING_APPROVAL", "en"));
    expect(approvalStatusLabel("APPROVED", "ar")).not.toBe(approvalStatusLabel("APPROVED", "en"));
  });
});

describe("work queue rendered markup", () => {
  it("renders loading state with landmarks, ARIA live and RTL/EN support", () => {
    const en = render(WorkQueueSurface, { actor, locale: "en" });
    expect(en).toContain('class="alan-queue"');
    expect(en).toContain('lang="en"');
    expect(en).toContain('dir="ltr"');
    expect(en).toContain('id="alan-queue-title"');
    expect(en).toContain('role="status"');
    expect(en).toContain('aria-live="polite"');
    expect(en).toContain('role="tablist"');
    expect(en).toContain('aria-selected="true"');
    expect(en).toContain("Loading work queue");
    expect(en).toContain("Loading approvals");
    expect(en).toContain("Loading notifications");
    // No fabricated task rows are present before data loads.
    expect(en).not.toContain("Follow up on staged attendance notice");
    expect(en).not.toContain("data-item-id");

    const ar = render(WorkQueueSurface, { actor, locale: "ar" });
    expect(ar).toContain('lang="ar"');
    expect(ar).toContain('dir="rtl"');
    expect(ar).toContain("قائمة العمل والموافقات");
    expect(ar).toContain("جارٍ تحميل قائمة العمل");
  });

  it("renders task card with owner, due, source, evidence, SLA and proof-gated complete", () => {
    const gated = task({
      requires_gate: true,
      approval_id: "apr_0001",
      status: "WAITING_APPROVAL",
      overdue: true,
      sla_escalation: "OVERDUE_NEEDS_LEADERSHIP",
      due_at: "2026-12-17T10:00:00+00:00",
    });
    const proof = evaluateCompletionProof(gated, [approval()], []);
    const html = render(TaskCard, {
      item: gated,
      locale: "en",
      actorId: actor.actorId,
      proof,
      onComplete: noop,
    });
    expect(html).toContain('data-proof="WAITING_APPROVAL"');
    expect(html).toContain('data-sla="OVERDUE"');
    expect(html).toContain("OVERDUE_NEEDS_LEADERSHIP");
    expect(html).toContain("Follow up on staged attendance notice");
    expect(text(html)).toContain("Teacher");
    expect(html).toContain("evd-001");
    expect(html).toContain("alan.attendance");
    expect(html).toContain('data-action="complete-task"');
    expect(html).toMatch(/data-action="complete-task"[^>]*disabled/);
    expect(html).toContain('href="#alan-queue-approval-apr_0001"');
    expect(html).toContain("Waiting for approval");
    expect(text(html)).toContain("Completion is on hold");

    const ready = task({ requires_gate: true, approval_id: "apr_0001", status: "OPEN" });
    const readyHtml = render(TaskCard, {
      item: ready,
      locale: "en",
      actorId: actor.actorId,
      proof: evaluateCompletionProof(ready, [approval({ status: "APPROVED" })], [outbox({ status: "SUCCEEDED" })]),
      onComplete: noop,
    });
    expect(readyHtml).toContain('data-proof="READY"');
    expect(readyHtml).not.toMatch(/data-action="complete-task"[^>]*disabled/);
    expect(readyHtml).toContain("out_0001");
  });

  it("tasks section shows explicit empty state and filters", () => {
    const empty = render(TasksSection, {
      items: [],
      locale: "en",
      actorId: actor.actorId,
      filter: "all",
      approvals: [],
      outboxRecords: [],
    });
    expect(empty).toContain('data-empty="tasks"');
    expect(text(empty)).toContain("No tasks match this view.");
    expect(empty).toContain('role="tablist"');
    expect(empty).toContain('data-filter="mine"');

    const loaded = render(TasksSection, {
      items: [task({ title: "Synthetic task one", status: "OPEN" })],
      locale: "ar",
      actorId: actor.actorId,
      filter: "open",
      approvals: [],
      outboxRecords: [],
      onComplete: noop,
    });
    expect(loaded).toContain('data-task-count="1"');
    expect(loaded).toContain("Synthetic task one");
    expect(loaded).toContain("قائمة المهام المشتركة");
  });

  it("renders handoffs and decision log with real empty states", () => {
    const emptyHandoffs = render(HandoffsSection, { handoffs: [], locale: "en" });
    expect(emptyHandoffs).toContain('data-empty="handoffs"');
    const handoffs = render(HandoffsSection, {
      handoffs: [
        {
          handoff_id: "wrk_0001:2",
          item_id: "wrk_0001",
          title: "Follow up on staged attendance notice",
          from_owner_id: "syn-actor-teacher",
          to_owner_id: "syn-actor-principal",
          reason: "Needs principal review",
          at: "2026-12-18T09:00:00+00:00",
        },
      ],
      locale: "en",
    });
    expect(handoffs).toContain("Needs principal review");
    expect(handoffs).toContain("Principal");

    const emptyDecisions = render(DecisionLogSection, { decisions: [], locale: "en" });
    expect(emptyDecisions).toContain('data-empty="decisions"');
    const decisions = render(DecisionLogSection, {
      decisions: [
        {
          decision_id: "wrk_0001:3",
          item_id: "wrk_0001",
          title: "Follow up on staged attendance notice",
          sequence: 3,
          at: "2026-12-18T10:00:00+00:00",
          actor_id: "syn-actor-principal",
          event: "completed",
          note: "Completed after approved action executed",
          approval_id: "apr_0001",
          outbox_id: "out_0001",
          outcome_ref: null,
        },
      ],
      locale: "en",
    });
    expect(decisions).toContain("Completed after approved action executed");
    expect(decisions).toContain("out_0001");
  });

  it("renders approval card with recipients, content, evidence, policy checks and explicit actions", () => {
    const html = render(ApprovalCard, {
      approval: approval({
        policy_checks: [
          { name: "PII scrub", status: "passed", detail: "No direct identifiers" },
        ],
      }),
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      onApprove: noop,
      onReject: noop,
      onRequestChanges: noop,
      onExecute: noop,
    });
    expect(html).toContain('data-approval-id="apr_0001"');
    expect(html).toContain('data-status="PENDING_HUMAN_APPROVAL"');
    expect(html).toContain("Family of student syn-stu-001");
    expect(html).toContain("Please review the attendance summary.");
    expect(html).toContain("evd-001");
    expect(html).toContain("PII scrub: passed — No direct identifiers");
    expect(html).toContain('data-action="approve"');
    expect(html).toContain('data-action="reject"');
    expect(html).toContain('data-action="request-changes"');
    expect(html).not.toContain('data-action="execute"');
    expect(html).toContain("<label");
    expect(html).toContain("Reason (required to reject or request changes)");

    const missingPolicy = render(ApprovalCard, {
      approval: approval(),
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      onApprove: noop,
    });
    expect(text(missingPolicy)).toContain("Record references");
    expect(missingPolicy).not.toContain("data-check-status");
  });

  it("shows execute only for approved actions and retry only for failed outbox rows", () => {
    const approved = render(ApprovalCard, {
      approval: approval({ status: "APPROVED" }),
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      onExecute: noop,
    });
    expect(approved).toContain('data-action="execute"');
    expect(approved).not.toContain('data-action="approve"');

    const failed = render(ApprovalCard, {
      approval: approval({ status: "APPROVED" }),
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [outbox({ status: "FAILED", attempts: 2, max_attempts: 3 })],
      onRetry: noop,
    });
    expect(failed).toContain('data-outbox-status="FAILED"');
    expect(failed).toContain('data-action="retry"');
    expect(failed).not.toContain('data-action="execute"');
    expect(text(failed)).toContain("The action did not finish. You can retry it.");

    const dead = render(ApprovalCard, {
      approval: approval({ status: "APPROVED" }),
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [outbox({ status: "DEAD_LETTER", attempts: 3, max_attempts: 3 })],
      onRetry: noop,
    });
    expect(dead).toContain('data-outbox-status="DEAD_LETTER"');
    expect(dead).not.toContain('data-action="retry"');
    expect(text(dead)).toContain("needs manual review");
    expect(text(dead)).toContain("Retry is not available here");
  });

  it("renders L5 dual-control state and never fabricates a second approval", () => {
    const l5 = approval({
      autonomy_level: "L5",
      action_class: "HIGH_STAKES",
      requires_dual_approval: true,
    });
    const fresh = render(ApprovalCard, {
      approval: l5,
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      onApprove: noop,
    });
    expect(fresh).toContain('data-dual-required="true"');
    expect(fresh).toContain('data-dual-status="NEEDS_TWO"');
    expect(fresh).toContain('data-dual-approved="0"');
    expect(text(fresh)).toMatch(/two different people must approve/i);
    expect(fresh).toContain('data-action="approve"');

    const oneRecorded = render(ApprovalCard, {
      approval: l5,
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      partialApprovers: { apr_0001: [actor.actorId] },
      onApprove: noop,
    });
    expect(oneRecorded).toContain('data-dual-status="ONE_RECORDED"');
    expect(oneRecorded).toContain('data-dual-approved="1"');
    expect(oneRecorded).toContain('data-action="waiting-second-approver"');
    expect(oneRecorded).not.toContain('data-action="approve"');
    expect(text(oneRecorded)).toMatch(/second different named approver/i);
    expect(text(oneRecorded)).toMatch(/cannot approve twice/i);

    const complete = render(ApprovalCard, {
      approval: { ...l5, approver_ids: ["syn-actor-principal", "syn-actor-nurse"], status: "APPROVED" },
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      onExecute: noop,
    });
    expect(complete).toContain('data-dual-status="COMPLETE"');
    expect(text(complete)).toContain("Principal");
    expect(text(complete)).toContain("School Nurse");
    expect(complete).toContain('data-action="execute"');
  });

  it("approvals section renders waiting/empty and notification center states", () => {
    const approvalsEmpty = render(ApprovalsSection, {
      approvals: [],
      outboxRecords: [],
      locale: "en",
      filter: "waiting",
    });
    expect(approvalsEmpty).toContain('data-empty="approvals"');
    expect(text(approvalsEmpty)).toContain("No approvals match this view.");

    const approvalsLoaded = render(ApprovalsSection, {
      approvals: [approval()],
      outboxRecords: [],
      locale: "en",
      actorId: actor.actorId,
      filter: "waiting",
      onApprove: noop,
    });
    expect(approvalsLoaded).toContain("Attendance notice to family");
    expect(approvalsLoaded).toContain("Approval inbox");

    const notificationsEmpty = render(NotificationsSection, {
      response: {
        notifications: [],
        counts: { pending: 0, dismissed: 0, acknowledged: 0 },
        delivery_mode: "staged_in_app",
      },
      locale: "en",
    });
    expect(notificationsEmpty).toContain('data-empty="notifications"');
    expect(notificationsEmpty).toContain('data-quiet-hours="not_configured"');
    expect(notificationsEmpty).toContain('data-delivery-mode="staged_in_app"');

    const notificationsLoaded = render(NotificationsSection, {
      response: {
        notifications: [
          {
            notification_id: "ntf-apr_0001",
            approval_id: "apr_0001",
            channel: "mobile_web",
            priority_score: 80,
            why_visible: "Approval is waiting for a named decision.",
            disposition: "notify",
            content_hash: "hash-001",
            at: "2026-12-18T08:30:00+00:00",
            status: "pending",
            outbound_sent: false,
          },
        ],
        counts: { pending: 1, dismissed: 0, acknowledged: 0 },
        delivery_mode: "staged_in_app",
        quiet_hours: { active: true, start: "20:00", end: "07:00", timezone: "Asia/Dubai" },
      },
      locale: "en",
      onDismiss: noop,
      onAcknowledge: noop,
    });
    expect(notificationsLoaded).toContain('data-notification-id="ntf-apr_0001"');
    expect(notificationsLoaded).toContain('data-action="dismiss-notification"');
    expect(notificationsLoaded).toContain('data-action="acknowledge-notification"');
    expect(notificationsLoaded).toContain('data-quiet-hours="configured"');
    expect(text(notificationsLoaded)).toContain("Quiet hours are active");
    expect(text(notificationsLoaded)).toContain("nothing was sent externally");
    expect(notificationsLoaded).toContain("pending:1,dismissed:0,acknowledged:0");
  });

  it("renders plain-language error/refusal blocks without bare machine-code headline", () => {
    const error = new Error("The request needs a second approver.");
    const html = render(ErrorBlock, { error, locale: "en" });
    expect(html).toContain('role="alert"');
    expect(html).toContain('data-refusal-code="UNKNOWN_ERROR"');
    expect(text(html)).toContain("The request needs a second approver.");

    const refusalHtml = render(ErrorBlock, {
      error: { __mock: true },
      locale: "en",
    });
    expect(text(refusalHtml)).toContain("I can't complete that request right now");
    expect(text(refusalHtml)).not.toBe("UNKNOWN_ERROR");

    const ar = render(ErrorBlock, { error, locale: "ar" });
    expect(ar).toContain('lang="ar"');
    expect(ar).toContain('dir="rtl"');
    expect(ar).toContain("تعذر إكمال ذلك");
  });

  it("renders accessible forms with labels and no pre-filled demo tasks", () => {
    const taskForm = render(CreateTaskForm, { locale: "en", onCreate: noop });
    expect(taskForm).toContain("<form");
    expect(taskForm).toContain('for="alan-queue-task-title"');
    expect(taskForm).toContain('id="alan-queue-task-title"');
    expect(taskForm).toContain('id="alan-queue-task-source"');
    expect(taskForm).toContain("Create task");
    expect(taskForm).not.toContain("Follow up on staged attendance notice");

    const handoffForm = render(CreateHandoffForm, { tasks: [], locale: "en", onCreate: noop });
    expect(handoffForm).toContain('id="alan-queue-handoff-item"');
    expect(handoffForm).toContain('id="alan-queue-handoff-reason"');
    expect(text(handoffForm)).toContain("No active tasks");
  });

  it("mock-only surface usage contains no secrets or real contact data", () => {
    const html = render(ApprovalCard, {
      approval: approval(),
      locale: "en",
      actorId: actor.actorId,
      outboxRecords: [],
      onApprove: noop,
    });
    expect(html).not.toMatch(/@(gmail|outlook|hotmail)\.com/i);
    expect(html).not.toMatch(/\+971\d{6,}/);
    expect(html).not.toMatch(/password|api[_-]?key|bearer\s+\w+/i);
    expect(html).not.toContain("school_id=");
    expect(html).not.toContain("syn-school-001");
    expect(text(html)).toContain("Attendance notice to family");
    expect(vi.isMockFunction(noop)).toBe(false);
  });
});
