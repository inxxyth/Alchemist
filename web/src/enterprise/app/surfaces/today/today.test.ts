import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { SessionActor } from "../../session";
import {
  DEFAULT_SNOOZE_HOURS,
  FEEDBACK_ACTIONS,
  TodayRequestError,
  TodaySurface,
  TodaySurfaceView,
  buildFeedbackBody,
  feedbackEndpoint,
  fetchToday,
  normalizeTodayError,
  normalizeTodayPayload,
  plainTodayError,
  submitSignalFeedback,
  todayEndpoint,
  type TodayCardModel,
  type TodaySurfaceState,
} from "./TodaySurface";

const ACTOR: SessionActor = {
  actorId: "syn-actor-001",
  actorType: "staff",
  groupId: "syn-group-001",
  schoolId: "syn-school-001",
  roles: ["principal"],
  scopes: ["school:syn-school-001"],
};

interface RecordedRequest {
  url: string;
  method: string;
  headers: Record<string, string>;
  body?: string;
  credentials?: RequestCredentials;
}

interface MockReply {
  status: number;
  body: unknown;
}

function makeFetch(
  handler: (req: RecordedRequest) => MockReply | Promise<MockReply>,
): { fetchImpl: (input: string, init?: RequestInit) => Promise<Response>; calls: RecordedRequest[] } {
  const calls: RecordedRequest[] = [];
  const fetchImpl = async (
    input: string,
    init?: RequestInit,
  ): Promise<Response> => {
    const headers: Record<string, string> = {};
    const rawHeaders = init?.headers;
    if (rawHeaders && typeof rawHeaders === "object" && !Array.isArray(rawHeaders)) {
      for (const [key, value] of Object.entries(rawHeaders)) {
        if (typeof value === "string") headers[key] = value;
      }
    }
    const req: RecordedRequest = {
      url: input,
      method: init?.method ?? "GET",
      headers,
      ...(typeof init?.body === "string" ? { body: init.body } : {}),
      credentials: init?.credentials,
    };
    calls.push(req);
    const reply = await handler(req);
    return {
      ok: reply.status >= 200 && reply.status < 300,
      status: reply.status,
      json: async () => reply.body,
      headers: { get: () => null },
    } as unknown as Response;
  };
  return { fetchImpl, calls };
}

function headerValue(req: RecordedRequest, name: string): string | undefined {
  const target = name.toLowerCase();
  for (const [key, value] of Object.entries(req.headers)) {
    if (key.toLowerCase() === target) return value;
  }
  return undefined;
}

function renderView(
  state: TodaySurfaceState,
  overrides: Partial<Parameters<typeof TodaySurfaceView>[0]> = {},
): string {
  return renderToStaticMarkup(
    createElement(TodaySurfaceView, {
      state,
      locale: "en",
      actorRole: "principal",
      ...overrides,
    }),
  );
}

function renderReady(
  payload: unknown,
  overrides: Partial<Parameters<typeof TodaySurfaceView>[0]> = {},
): string {
  return renderView(
    { status: "ready", data: normalizeTodayPayload(payload) },
    overrides,
  );
}

function syntheticCard(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    card_id: "sig-syn-001",
    bucket: "DECIDE_NOW",
    title: "Attendance follow-up review",
    summary: "Check the attendance pattern before deciding the next step.",
    why_seeing_this: "You own attendance follow-ups for this section.",
    source_type: "student_attendance_ladder",
    source_id: "syn-stu-001",
    priority: 88,
    evidence_ids: ["ev-syn-1", "ev-syn-2"],
    due_date: "2026-12-18",
    ...overrides,
  };
}

function syntheticPayload(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  const cards = [
    syntheticCard(),
    syntheticCard({
      card_id: "today-approval-syn-001",
      bucket: "APPROVE",
      title: "Approval waiting: attendance letter",
      summary: "A named staff member must approve this draft.",
      why_seeing_this: "It was staged for your approval role.",
      source_type: "approval",
      source_id: "syn-apr-001",
      approval_id: "syn-apr-001",
      priority: 90,
      evidence_ids: ["ev-syn-3"],
    }),
    syntheticCard({
      card_id: "today-task-syn-001",
      bucket: "REVIEW_TODAY",
      title: "Review attendance summary",
      summary: "Assigned task due this week.",
      why_seeing_this: "You are assigned this review task.",
      source_type: "task",
      source_id: "syn-task-001",
      priority: 50,
      evidence_ids: [],
    }),
    syntheticCard({
      card_id: "today-fyi-syn-001",
      bucket: "FYI",
      title: "Policy update note",
      summary: "A routine note for staff.",
      why_seeing_this: "Your role receives routine updates.",
      source_type: "notice",
      source_id: "syn-note-001",
      priority: 10,
      evidence_ids: [],
    }),
    syntheticCard({
      card_id: "sig-syn-002",
      bucket: "WATCHING",
      title: "Watch section trends",
      summary: "Keep an eye on attendance over the coming week.",
      why_seeing_this: "This signal is routed to your role for watching.",
      source_type: "signal",
      source_id: "syn-sec-001",
      priority: 35,
      evidence_ids: ["ev-syn-4"],
    }),
  ];
  return {
    actor_id: "syn-actor-001",
    group_id: "syn-group-001",
    school_id: "syn-school-001",
    generated_at: "2026-12-18T06:00:00+04:00",
    local_date: "2026-12-18",
    school_day: true,
    rhythm_note: "School day",
    cards,
    counts: {
      DECIDE_NOW: 1,
      APPROVE: 1,
      REVIEW_TODAY: 1,
      FYI: 1,
      WATCHING: 1,
    },
    empty: false,
    empty_message: null,
    push_budget: { used: 2, limit: 5 },
    quiet_hours: { active: true, start_hour: 20, end_hour: 7 },
    ...overrides,
  };
}

function visibleText(html: string): string {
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

describe("Today surface endpoints and loading", () => {
  it("renders the loading state before any data arrives", () => {
    const html = renderToStaticMarkup(
      createElement(TodaySurface, { actor: ACTOR, locale: "en" }),
    );
    expect(html).toContain('class="alan-today"');
    expect(html).toContain('data-state="loading"');
    expect(html).toContain('aria-busy="true"');
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-live="polite"');
    expect(html).toContain("Loading today&#x27;s work…");
    expect(html).toContain('lang="en"');
    expect(html).toContain('dir="ltr"');
  });

  it("builds encoded endpoints and defaults", () => {
    expect(todayEndpoint()).toBe("/api/enterprise/v1/today");
    expect(todayEndpoint("/api/custom/")).toBe("/api/custom/today");
    expect(feedbackEndpoint("sig-syn/001")).toBe(
      "/api/enterprise/v1/proactive/signals/sig-syn%2F001/feedback",
    );
  });

  it("fetches Today with credentials and normalizes the live payload", async () => {
    const payload = syntheticPayload();
    const { fetchImpl, calls } = makeFetch(() => ({ status: 200, body: payload }));
    const model = await fetchToday({ fetchImpl });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("/api/enterprise/v1/today");
    expect(calls[0].method).toBe("GET");
    expect(calls[0].credentials).toBe("include");
    expect(headerValue(calls[0], "Accept")).toBe("application/json");
    expect(model.cards.map((card) => card.bucket)).toEqual([
      "DECIDE_NOW",
      "APPROVE",
      "REVIEW_TODAY",
      "FYI",
      "WATCHING",
    ]);
    expect(model.cards[0].signalId).toBe("sig-syn-001");
    expect(model.cards[1].signalId).toBeNull();
    expect(model.cards[0].evidenceCount).toBe(2);
    expect(model.counts).toEqual({
      DECIDE_NOW: 1,
      APPROVE: 1,
      REVIEW_TODAY: 1,
      FYI: 1,
      WATCHING: 1,
    });
    expect(model.pushBudget).toEqual({ used: 2, limit: 5, remaining: null });
    expect(model.quietHours).toEqual({
      active: true,
      start: "20:00",
      end: "07:00",
    });
  });

  it("normalizes defensive fields, derives signal id and drops unknown buckets", () => {
    const model = normalizeTodayPayload({
      generated_at: "2026-12-18T06:00:00+04:00",
      counts: { APPROVE: 3 },
      cards: [
        syntheticCard({ card_id: "sig-syn-010", bucket: "DECIDE_NOW" }),
        syntheticCard({
          card_id: "today-task-syn-010",
          bucket: "REVIEW_TODAY",
          source_type: "task",
          evidence_ids: [],
        }),
        syntheticCard({ card_id: "bad-syn-001", bucket: "UNKNOWN" }),
      ],
      low_signal: true,
      low_signal_message: "Few routine items today.",
      push_budget: 4,
      quiet_hours: true,
    });
    expect(model.cards).toHaveLength(2);
    expect(model.cards[0].signalId).toBe("sig-syn-010");
    expect(model.cards[1].signalId).toBeNull();
    expect(model.cards[1].evidenceCount).toBe(0);
    expect(model.counts.APPROVE).toBe(3);
    expect(model.counts.DECIDE_NOW).toBe(1);
    expect(model.counts.REVIEW_TODAY).toBe(1);
    expect(model.empty).toBe(false);
    expect(model.lowSignal).toBe(true);
    expect(model.lowSignalMessage).toBe("Few routine items today.");
    expect(model.pushBudget).toEqual({ used: null, limit: 4, remaining: null });
    expect(model.quietHours).toEqual({
      active: true,
      start: null,
      end: null,
    });

    const blank = normalizeTodayPayload(null);
    expect(blank.cards).toEqual([]);
    expect(blank.empty).toBe(true);
    expect(blank.counts.WATCHING).toBe(0);
  });
});

describe("Today live rendering", () => {
  it("renders all five bucket sections in stable order with card details", () => {
    const body = syntheticPayload();
    const html = renderReady(body);
    const bucketOrder = ["DECIDE_NOW", "APPROVE", "REVIEW_TODAY", "FYI", "WATCHING"];
    let previous = -1;
    for (const bucket of bucketOrder) {
      const index = html.indexOf(`data-today-bucket="${bucket}"`);
      expect(index).toBeGreaterThan(previous);
      previous = index;
    }
    expect(html.match(/data-card-id="/g)?.length).toBe(5);
    expect(html).toContain('data-card-id="sig-syn-001"');
    expect(html).toContain("Attendance follow-up review");
    expect(html).toContain("Check the attendance pattern before deciding the next step.");
    expect(html).toContain("Why am I seeing this?");
    expect(html).toContain("You own attendance follow-ups for this section.");
    expect(html).toContain("High priority");
    expect(html).toContain("Needs attention");
    expect(html).toContain("Routine");
    expect(html).toContain("2 supporting records");
    expect(html).toContain("1 supporting record");
    expect(html).toContain("No linked supporting records");
    expect(html).toContain('data-due-date="2026-12-18"');
    expect(html).toContain("Due");
    expect(html).not.toContain("ev-syn-1");
    expect(html).not.toContain("ev-syn-3");
    expect(html).not.toContain("undefined");
    expect(html).not.toContain("[object Object]");
  });

  it("renders source deep links with type, id and approval id", () => {
    const html = renderReady(syntheticPayload());
    expect(html).toContain(
      'href="#/source/student_attendance_ladder/syn-stu-001"',
    );
    expect(html).toContain(
      'href="#/source/approval/syn-apr-001?approval_id=syn-apr-001"',
    );
    expect(html).toContain("Review approval");
    expect(html).toContain("Open source record");
    expect(html).toContain('data-source-type="approval"');
    expect(html).toContain('data-approval-id="syn-apr-001"');
  });

  it("renders push budget, quiet hours and rhythm context when returned", () => {
    const html = renderReady(syntheticPayload());
    expect(html).toContain('data-push-budget="true"');
    expect(html).toContain("Push budget: 2 of 5 used today");
    expect(html).toContain('data-quiet-hours="true"');
    expect(html).toContain("Quiet hours are active (20:00–07:00)");
    expect(html).toContain("data-rhythm-note");
    expect(html).toContain("School day");
    expect(html).toContain("Shown for Principal");

    const withoutMeta = renderReady(
      syntheticPayload({ push_budget: undefined, quiet_hours: undefined }),
    );
    expect(withoutMeta).not.toContain('data-push-budget="true"');
    expect(withoutMeta).not.toContain('data-quiet-hours="true"');
  });

  it("renders an explicit empty state without fabricating cards", () => {
    const html = renderReady({
      actor_id: "syn-actor-001",
      cards: [],
      counts: {
        DECIDE_NOW: 0,
        APPROVE: 0,
        REVIEW_TODAY: 0,
        FYI: 0,
        WATCHING: 0,
      },
      empty: true,
      empty_message: "No live signals need your attention today.",
    });
    expect(html).toContain('data-empty="true"');
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-live="polite"');
    expect(html).toContain("Nothing needs your attention right now");
    expect(html).toContain("No live signals need your attention today.");
    expect(html).not.toContain("data-card-id=");
    expect(html).not.toContain("data-today-bucket=");

    const fallback = renderReady({ cards: [], empty: true });
    expect(fallback).toContain(
      "There are no items waiting for your role today",
    );
  });

  it("renders a low-signal state from API data", () => {
    const html = renderReady({
      cards: [],
      empty: true,
      low_signal: true,
      low_signal_message: "Only routine items came in today.",
    });
    expect(html).toContain('data-low-signal="true"');
    expect(html).toContain('role="status"');
    expect(html).toContain("Low signal");
    expect(html).toContain("Low-signal day");
    expect(html).toContain("Only routine items came in today.");
  });
});

describe("Today plain-language errors and refusals", () => {
  it("renders refusal details in plain language and keeps the code out of the headline", () => {
    const error = normalizeTodayError(
      new TodayRequestError({
        code: "ACL_DENIED",
        status: 403,
        rawMessage: "Your role is not permitted to view that.",
        missing: ["a staff role permitted to view Today"],
        nextSteps: ["Ask a school administrator for the right role"],
        requestId: "req-syn-1",
      }),
      "en",
    );
    const html = renderView({ status: "error", error });
    const visible = visibleText(html);
    expect(html).toContain('data-state="error"');
    expect(html).toContain('role="alert"');
    expect(html).toContain('data-refusal-code="ACL_DENIED"');
    expect(visible).toContain("role or scope does not include it");
    expect(visible).not.toContain("ACL_DENIED");
    expect(visible).toContain("Your role is not permitted to view that.");
    expect(visible).toContain("What's missing");
    expect(visible).toContain("What you can try");
    expect(visible).toContain("Ask a school administrator for the right role");
    expect(visible).toContain("Try again");
  });

  it("translates feature-disabled and unknown errors without bare machine codes", () => {
    const disabled = plainTodayError("FEATURE_DISABLED", "en");
    expect(disabled).toContain("not switched on for this school yet");
    expect(disabled).not.toBe("FEATURE_DISABLED");

    const unknown = plainTodayError("SOME_NEW_MACHINE_CODE", "en");
    expect(unknown).not.toBe("SOME_NEW_MACHINE_CODE");
    expect(unknown).not.toMatch(/^[A-Z][A-Z0-9_]+$/);

    const arabic = plainTodayError("FEATURE_DISABLED", "ar");
    expect(arabic).toContain("غير مفعّل");
    expect(arabic).not.toBe("FEATURE_DISABLED");
  });

  it("normalizes a refused fetch response with missing and next steps", async () => {
    const { fetchImpl } = makeFetch(() => ({
      status: 403,
      body: {
        status: "refused",
        code: "TENANT_DENIED",
        message: "That record belongs to another school.",
        missing: ["a signal belonging to your authenticated school"],
        next_steps: ["Open the signal from the school session that owns it"],
        request_id: "req-syn-2",
      },
    }));
    let caught: unknown;
    try {
      await fetchToday({ fetchImpl });
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(TodayRequestError);
    const plain = normalizeTodayError(caught, "en");
    expect(plain.code).toBe("TENANT_DENIED");
    expect(plain.headline).toContain("different school or group");
    expect(plain.missing).toHaveLength(1);
    expect(plain.nextSteps).toHaveLength(1);
    expect(plain.requestId).toBe("req-syn-2");

    const html = renderView({ status: "error", error: plain });
    const visible = visibleText(html);
    expect(visible).not.toContain("TENANT_DENIED");
    expect(html).toContain('data-refusal-code="TENANT_DENIED"');
  });

  it("maps network failures to a plain connection message", async () => {
    const { fetchImpl } = makeFetch(() => {
      throw new TypeError("fetch failed");
    });
    let caught: unknown;
    try {
      await fetchToday({ fetchImpl });
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(TodayRequestError);
    const plain = normalizeTodayError(caught, "en");
    expect(plain.code).toBe("NETWORK_ERROR");
    expect(plain.headline).toContain("can't reach the school service");
    expect(plain.headline).not.toContain("NETWORK_ERROR");
  });
});

describe("Today feedback actions", () => {
  it("renders feedback controls when a signal id is available", () => {
    const html = renderReady(syntheticPayload());
    expect(html).toContain('data-feedback-available="true"');
    expect(html).toContain('role="group"');
    for (const action of FEEDBACK_ACTIONS) {
      expect(html).toContain(`data-today-action="${action}"`);
    }
    expect(html).toContain(">Accept<");
    expect(html).toContain(">Dismiss<");
    expect(html).toContain(">Snooze<");
    expect(html).toContain(">Correct<");
    expect(html).toContain(
      "Feedback only records your preference; nothing is sent or changed directly.",
    );
  });

  it("disables controls and explains when no signal id is available", () => {
    const html = renderReady({
      cards: [syntheticCard({ card_id: "today-task-syn-009", source_type: "task" })],
      empty: false,
    });
    expect(html).toContain('data-feedback-available="false"');
    expect(html).toContain('data-feedback-unavailable="true"');
    expect(html).toContain("Feedback isn&#x27;t available for this item.");
    expect(html).toContain("disabled");
    expect(html).not.toContain('data-signal-id="today-task-syn-009"');
  });

  it("renders pending, success and error feedback states accessibly", () => {
    const card: TodayCardModel = normalizeTodayPayload(
      syntheticPayload({ cards: [syntheticCard()] }),
    ).cards[0];
    const pending = renderView(
      { status: "ready", data: normalizeTodayPayload(syntheticPayload({ cards: [syntheticCard()] })) },
      {
        feedback: {
          [card.cardId]: { status: "pending", action: "snooze" },
        },
      },
    );
    expect(pending).toContain('data-today-action="snooze" disabled');
    expect(pending).toContain('role="status"');
    expect(pending).toContain("Saving feedback…");

    const success = renderView(
      { status: "ready", data: normalizeTodayPayload(syntheticPayload({ cards: [syntheticCard()] })) },
      {
        feedback: {
          [card.cardId]: { status: "success", action: "accept" },
        },
      },
    );
    expect(success).toContain("Feedback recorded.");

    const failed = renderView(
      { status: "ready", data: normalizeTodayPayload(syntheticPayload({ cards: [syntheticCard()] })) },
      {
        feedback: {
          [card.cardId]: {
            status: "error",
            action: "correct",
            error: normalizeTodayError(
              new TodayRequestError({ code: "NOT_FOUND", status: 404 }),
              "en",
            ),
          },
        },
      },
    );
    expect(failed).toContain('role="alert"');
    expect(failed).toContain('data-refusal-code="NOT_FOUND"');
    expect(failed).toContain("That item was not found in your school.");
    expect(visibleText(failed)).not.toContain("NOT_FOUND");
  });

  it("posts each feedback action to the signal endpoint with CSRF and payload", async () => {
    const { fetchImpl, calls } = makeFetch(() => ({
      status: 200,
      body: { status: "recorded", feedback: { action: "accept" } },
    }));
    for (const action of FEEDBACK_ACTIONS) {
      await submitSignalFeedback({
        signalId: "sig-syn/001",
        action,
        fetchImpl,
        readCsrf: () => "syn-csrf-token",
      });
    }
    expect(calls).toHaveLength(4);
    expect(calls.map((call) => call.method)).toEqual([
      "POST",
      "POST",
      "POST",
      "POST",
    ]);
    for (const [index, call] of calls.entries()) {
      expect(call.url).toBe(
        "/api/enterprise/v1/proactive/signals/sig-syn%2F001/feedback",
      );
      expect(call.credentials).toBe("include");
      expect(headerValue(call, "X-CSRF-Token")).toBe("syn-csrf-token");
      expect(headerValue(call, "Content-Type")).toBe("application/json");
      const body = JSON.parse(call.body ?? "{}") as Record<string, unknown>;
      expect(body.action).toBe(FEEDBACK_ACTIONS[index]);
      if (FEEDBACK_ACTIONS[index] === "snooze") {
        expect(body.snooze_hours).toBe(DEFAULT_SNOOZE_HOURS);
      } else {
        expect(body.snooze_hours).toBeUndefined();
      }
      expect(body.note).toBeUndefined();
    }
  });

  it("supports snooze hours, notes, custom base URL and omitted CSRF token", async () => {
    const { fetchImpl, calls } = makeFetch(() => ({
      status: 200,
      body: { status: "recorded" },
    }));
    await submitSignalFeedback({
      signalId: "sig-syn-002",
      action: "snooze",
      fetchImpl,
      baseUrl: "/api/custom/",
      csrfToken: null,
      snoozeHours: 12,
      note: "  later please  ",
    });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(
      "/api/custom/proactive/signals/sig-syn-002/feedback",
    );
    expect(headerValue(calls[0], "X-CSRF-Token")).toBeUndefined();
    expect(JSON.parse(calls[0].body ?? "{}")).toEqual({
      action: "snooze",
      snooze_hours: 12,
      note: "later please",
    });
    expect(buildFeedbackBody("snooze").snooze_hours).toBe(DEFAULT_SNOOZE_HOURS);
    expect(buildFeedbackBody("correct", { note: "   " })).toEqual({
      action: "correct",
    });
  });

  it("surfaces feedback endpoint refusals as plain errors", async () => {
    const { fetchImpl } = makeFetch(() => ({
      status: 403,
      body: {
        status: "refused",
        code: "ACL_DENIED",
        message: "No role matched this signal.",
        missing: ["a role that this signal is addressed to"],
        next_steps: ["Ask the signal owner to route it to your role"],
      },
    }));
    let caught: unknown;
    try {
      await submitSignalFeedback({
        signalId: "sig-syn-003",
        action: "dismiss",
        fetchImpl,
        csrfToken: "syn-csrf-token",
      });
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(TodayRequestError);
    const plain = normalizeTodayError(caught, "en");
    expect(plain.code).toBe("ACL_DENIED");
    expect(plain.headline).toContain("role or scope does not include it");
    expect(plain.headline).not.toContain("ACL_DENIED");
  });
});

describe("Today Arabic, RTL and accessibility", () => {
  it("renders Arabic labels with RTL direction and no English fixed headings", () => {
    const html = renderToStaticMarkup(
      createElement(TodaySurfaceView, {
        state: {
          status: "ready",
          data: normalizeTodayPayload(syntheticPayload()),
        },
        locale: "ar",
        actorRole: "principal",
      }),
    );
    expect(html).toContain('lang="ar"');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain('data-locale="ar"');
    expect(html).toContain('data-dir="rtl"');
    expect(html).toContain("اليوم");
    expect(html).toContain("قرّر الآن");
    expect(html).toContain("بانتظار الموافقة");
    expect(html).toContain("لماذا أرى هذا؟");
    expect(html).toContain("قبول");
    expect(html).toContain("تأجيل");
    expect(html).toContain("أولوية عالية");
    expect(html).toContain("سجلات دعم: 2");
    expect(html).toContain("ميزانية الإشعارات");
    expect(html).toContain("ساعات الهدوء");
    expect(visibleText(html)).not.toContain("Why am I seeing this?");
  });

  it("uses accessible headings, section labels and live regions", () => {
    const ready = renderReady(syntheticPayload());
    expect(ready).toContain('<h1 id="alan-today-title"');
    expect(ready).toContain('aria-labelledby="alan-today-title"');
    expect(ready).toContain(
      'aria-labelledby="alan-today-bucket-DECIDE_NOW"',
    );
    expect(ready).toContain("Counts by priority bucket");
    expect(ready).toContain('type="button"');
    expect(ready).toContain("aria-label=");

    const loading = renderView({ status: "loading" });
    expect(loading).toContain('aria-busy="true"');
    expect(loading).toContain('aria-live="polite"');

    const empty = renderReady({ cards: [], empty: true });
    expect(empty).toContain('data-empty="true"');
    expect(empty).toContain('aria-live="polite"');

    const error = renderView({
      status: "error",
      error: normalizeTodayError(
        new TodayRequestError({ code: "HTTP_ERROR", status: 500 }),
        "en",
      ),
    });
    expect(error).toContain('role="alert"');
    expect(error).toContain("Try again");
  });

  it("keeps synthetic output free of PII patterns and never renders evidence ids", () => {
    const html = renderReady(syntheticPayload());
    const visible = visibleText(html);
    expect(visible).not.toMatch(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/);
    expect(visible).not.toMatch(/Bearer\s+[A-Za-z0-9._-]+/);
    expect(visible).not.toMatch(/api[_-]?key/i);
    expect(visible).not.toContain("syn-csrf-token");
    expect(visible).not.toContain("password");
    expect(visible).not.toContain("ev-syn-");
    expect(html).not.toContain("data:image");
  });
});
