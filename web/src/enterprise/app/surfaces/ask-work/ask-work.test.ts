import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { isMachineCodeHeadline } from "../../../i18n/i18n";
import { AskWorkSurface, AskWorkView } from "./AskWorkSurface";
import { AskWorkApiError, createAskWorkApi } from "./api";
import {
  awCopyKeys,
  awT,
  formatWorkedFor,
  hasAwCopy,
  liveStateLabel,
  plainErrorText,
  sendFailureText,
} from "./copy";
import {
  buildThreadEventsRequest,
  connectThreadEvents,
  createSseParser,
  parseSseText,
} from "./sse";
import {
  applySseEvent,
  buildRefusalNotice,
  buildSourceViews,
  createInitialAskWorkState,
  deriveProjects,
  durationFromEvent,
  mergeThreadEvents,
  refusalFromResponse,
  traceSummary,
} from "./state";
import {
  UPLOAD_ACCEPT,
  MAX_UPLOAD_BYTES,
  uploadAvailabilityMessage,
  validateUpload,
} from "./upload";
import type {
  AskWorkFetch,
  AskWorkViewState,
  Locale,
  SessionActor,
  SseEvent,
  WorkTask,
  WorkspaceMessage,
  WorkspaceThread,
} from "./types";

const ACTOR: SessionActor = {
  actorId: "actor_001",
  actorType: "staff",
  groupId: "group_001",
  schoolId: "school_001",
  roles: ["principal"],
  scopes: ["read:school"],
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

function headerValue(req: RecordedRequest, name: string): string | undefined {
  const target = name.toLowerCase();
  for (const [key, value] of Object.entries(req.headers)) {
    if (key.toLowerCase() === target) return value;
  }
  return undefined;
}

function makeFetch(
  handler: (req: RecordedRequest) => MockReply | Promise<MockReply>,
): { fetchImpl: AskWorkFetch; calls: RecordedRequest[] } {
  const calls: RecordedRequest[] = [];
  const fetchImpl: AskWorkFetch = async (input, init) => {
    const headers: Record<string, string> = {};
    const raw = init?.headers;
    if (raw && !Array.isArray(raw)) {
      for (const [key, value] of Object.entries(raw as Record<string, string>)) {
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
    const ok = reply.status >= 200 && reply.status < 300;
    return {
      ok,
      status: reply.status,
      json: async () => reply.body,
      text: async () => JSON.stringify(reply.body),
      headers: { get: () => null },
    } as unknown as Response;
  };
  return { fetchImpl, calls };
}

function streamResponse(chunks: readonly string[]): Response {
  let index = 0;
  const encoder = new TextEncoder();
  const reader = {
    async read(): Promise<{ done: boolean; value?: Uint8Array }> {
      if (index >= chunks.length) return { done: true };
      const value = encoder.encode(chunks[index]);
      index += 1;
      return { done: false, value };
    },
  };
  return {
    ok: true,
    status: 200,
    body: { getReader: () => reader },
    json: async () => ({}),
    text: async () => chunks.join(""),
    headers: { get: () => null },
  } as unknown as Response;
}

function makeMessage(
  overrides: Partial<WorkspaceMessage> = {},
): WorkspaceMessage {
  return {
    message_id: "msg_001",
    role: "user",
    content: "Summarise attendance for the week",
    citations: [],
    evidence_ids: [],
    approval_ids: [],
    tool_trace: [],
    follow_ups: [],
    created_at: "2026-12-10T10:00:00+04:00",
    ...overrides,
  };
}

function makeThread(
  overrides: Partial<WorkspaceThread> = {},
): WorkspaceThread {
  return {
    thread_id: "thr_001",
    mode: "chat_research",
    title: "Attendance follow-up review",
    project_id: null,
    messages: [],
    outputs: [],
    sources: [],
    approval_ids: [],
    created_at: "2026-12-10T10:00:00+04:00",
    updated_at: "2026-12-10T10:00:00+04:00",
    ...overrides,
  };
}

function makeTask(overrides: Partial<WorkTask> = {}): WorkTask {
  return {
    item_id: "task_001",
    title: "Review attendance follow-up",
    source: "workspace",
    owner_id: "actor_001",
    status: "OPEN",
    due_at: null,
    evidence_refs: ["ev_001"],
    approval_id: null,
    requires_gate: false,
    created_at: "2026-12-10T10:00:00+04:00",
    updated_at: "2026-12-10T10:00:00+04:00",
    decision_log: [{ sequence: 1, event: "created" }],
    ...overrides,
  };
}

function renderView(overrides: Partial<AskWorkViewState> = {}): string {
  const locale: Locale = overrides.locale ?? "en";
  const state = createInitialAskWorkState(ACTOR, locale, overrides);
  return renderToStaticMarkup(createElement(AskWorkView, { state }));
}

function modeButtonTag(html: string, mode: string): string {
  const match = new RegExp(
    `<button[^>]*data-mode-option="${mode}"[^>]*>`,
  ).exec(html);
  expect(match).not.toBeNull();
  return match?.[0] ?? "";
}

function excerpt(html: string, marker: string, closing: string): string {
  const idx = html.indexOf(marker);
  expect(idx).toBeGreaterThan(-1);
  const start = html.lastIndexOf("<div", idx);
  const end = html.indexOf(closing, idx);
  expect(end).toBeGreaterThan(start);
  return html.slice(start, end);
}

describe("Ask & Work copy", () => {
  it("provides plain EN/AR copy for every key with no machine-code headlines", () => {
    for (const key of awCopyKeys()) {
      expect(hasAwCopy(key)).toBe(true);
      const en = awT(key, "en");
      const ar = awT(key, "ar");
      expect(en.trim().length).toBeGreaterThan(0);
      expect(ar.trim().length).toBeGreaterThan(0);
      expect(en).not.toBe(key);
      expect(ar).not.toBe(key);
      expect(isMachineCodeHeadline(en)).toBe(false);
      expect(isMachineCodeHeadline(ar)).toBe(false);
      expect(en).not.toContain("NO_EVIDENCE");
      expect(ar).not.toContain("NO_EVIDENCE");
    }
  });

  it("turns a bare refusal code into a plain-language headline", () => {
    const notice = buildRefusalNotice(
      "NO_EVIDENCE",
      "NO_EVIDENCE",
      ["A connected school dataset", "NO_EVIDENCE"],
      ["Connect school records"],
      "en",
    );
    expect(notice.code).toBe("NO_EVIDENCE");
    expect(notice.headline).not.toBe("NO_EVIDENCE");
    expect(isMachineCodeHeadline(notice.headline)).toBe(false);
    expect(notice.body).not.toBe("NO_EVIDENCE");
    expect(notice.missing).toEqual(["A connected school dataset"]);
    expect(notice.nextSteps).toEqual(["Connect school records"]);
  });

  it("formats worked-for durations and offline errors in plain language", () => {
    expect(formatWorkedFor(1200, "en")).toBe("Worked for 1.2s");
    expect(formatWorkedFor(125000, "en")).toBe("Worked for 2m 5s");
    expect(formatWorkedFor(-1, "en")).toBeNull();
    expect(formatWorkedFor(1200, "ar")).toContain("استغرق العمل");
    const offline = new AskWorkApiError("OFFLINE", 0);
    const text = sendFailureText(offline, "en");
    expect(text.toLowerCase()).toContain("offline");
    expect(text).not.toBe("OFFLINE");
    expect(isMachineCodeHeadline(text)).toBe(false);
    expect(plainErrorText(new AskWorkApiError("FORBIDDEN", 403), "ar")).not.toBe(
      "FORBIDDEN",
    );
  });
});

describe("Ask & Work API", () => {
  it("lists, creates, reloads persisted threads and keeps CSRF out of URLs/bodies", async () => {
    const persisted = makeThread({ thread_id: "thr_002", mode: "work" });
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.method === "GET" && req.url.endsWith("/threads")) {
        return { status: 200, body: { threads: [persisted], count: 1 } };
      }
      if (req.method === "POST" && req.url.endsWith("/threads")) {
        const body = JSON.parse(req.body ?? "{}") as Record<string, unknown>;
        return {
          status: 201,
          body: makeThread({
            thread_id: "thr_003",
            mode: body.mode === "work" ? "work" : "chat_research",
            title: typeof body.title === "string" ? body.title : "",
            project_id:
              typeof body.project_id === "string" ? body.project_id : null,
          }),
        };
      }
      if (req.method === "GET" && req.url.endsWith("/threads/thr_002")) {
        return {
          status: 200,
          body: {
            ...persisted,
            messages: [
              makeMessage({
                message_id: "msg_001",
                role: "assistant",
                content: "The attendance review is ready for a person to check.",
              }),
            ],
          },
        };
      }
      return { status: 404, body: { status: "error", code: "NOT_FOUND" } };
    });
    const api = createAskWorkApi({
      baseUrl: "/api/enterprise/v1",
      fetchImpl,
      readCsrf: () => "csrf-preview-token",
    });

    const listed = await api.listThreads();
    expect(listed).toHaveLength(1);
    expect(listed[0].thread_id).toBe("thr_002");
    expect(calls[0].url).toBe("/api/enterprise/v1/threads");
    expect(calls[0].credentials).toBe("include");
    expect(headerValue(calls[0], "X-CSRF-Token")).toBeUndefined();

    const created = await api.createThread({
      mode: "work",
      title: "Prepare attendance follow-up",
      project_id: "attendance",
    });
    expect(created.thread_id).toBe("thr_003");
    expect(created.mode).toBe("work");
    const postCall = calls[1];
    expect(postCall.method).toBe("POST");
    expect(postCall.url).toBe("/api/enterprise/v1/threads");
    expect(headerValue(postCall, "X-CSRF-Token")).toBe("csrf-preview-token");
    expect(JSON.parse(postCall.body ?? "{}")).toEqual({
      mode: "work",
      title: "Prepare attendance follow-up",
      project_id: "attendance",
    });
    expect(postCall.url).not.toContain("csrf-preview-token");
    expect(postCall.body ?? "").not.toContain("csrf-preview-token");

    // Simulate a browser reload: a fresh client restores the persisted thread.
    const reloadedApi = createAskWorkApi({
      baseUrl: "/api/enterprise/v1",
      fetchImpl,
      readCsrf: () => "csrf-preview-token",
    });
    const reloaded = await reloadedApi.getThread("thr_002");
    expect(reloaded.thread_id).toBe("thr_002");
    expect(reloaded.messages).toHaveLength(1);
    expect(reloaded.messages[0].content).toContain("ready for a person to check");
  });

  it("sends messages with work fields and maps refusals/offline errors to plain text", async () => {
    const thread = makeThread({
      messages: [
        makeMessage({
          message_id: "msg_002",
          role: "assistant",
          content: "I can't research that without connected school records.",
        }),
      ],
    });
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.method === "POST" && req.url.endsWith("/threads/thr_001/messages")) {
        return {
          status: 200,
          body: {
            thread,
            assistant_message_id: "msg_002",
            status: "refused",
            refusal: {
              status: "refused",
              code: "NO_EVIDENCE",
              message: "NO_EVIDENCE",
              missing: ["A connected school dataset"],
              next_steps: ["Connect school records and try again"],
            },
          },
        };
      }
      return { status: 500, body: { status: "error", code: "HTTP_ERROR" } };
    });
    const api = createAskWorkApi({ fetchImpl, readCsrf: () => null });
    const response = await api.sendMessage("thr_001", "Draft follow-up", {
      stageWork: true,
    });
    expect(JSON.parse(calls[0].body ?? "{}")).toEqual({
      content: "Draft follow-up",
      stage_work: true,
    });
    expect(response.thread.thread_id).toBe("thr_001");
    const refusal = refusalFromResponse(response, "en");
    expect(refusal).not.toBeNull();
    expect(refusal?.code).toBe("NO_EVIDENCE");
    expect(refusal?.headline).not.toBe("NO_EVIDENCE");
    expect(isMachineCodeHeadline(refusal?.headline ?? "")).toBe(false);
    expect(refusal?.body ?? "").not.toBe("NO_EVIDENCE");
    expect(refusal?.missing).toEqual(["A connected school dataset"]);

    const offlineApi = createAskWorkApi({
      fetchImpl: async () => {
        throw new TypeError("network unavailable");
      },
    });
    await expect(offlineApi.listThreads()).rejects.toMatchObject({
      code: "OFFLINE",
    });

    const forbidden = makeFetch(() => ({
      status: 403,
      body: { status: "error", code: "FORBIDDEN", message: "FORBIDDEN" },
    }));
    const forbiddenApi = createAskWorkApi({ fetchImpl: forbidden.fetchImpl });
    let caught: unknown = null;
    try {
      await forbiddenApi.getThread("thr_001");
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(AskWorkApiError);
    expect(plainErrorText(caught, "en")).not.toBe("FORBIDDEN");
    expect((caught as AskWorkApiError).userMessage("en")).not.toContain("FORBIDDEN");
  });

  it("lists, creates and hands off internal work tasks", async () => {
    const task = makeTask();
    const updated = makeTask({
      owner_id: "actor_002",
      decision_log: [
        { sequence: 1, event: "created" },
        { sequence: 2, event: "handoff", note: "Shifted to cover lead" },
      ],
    });
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.method === "GET" && req.url.endsWith("/work/tasks")) {
        return { status: 200, body: { tasks: [task], count: 1 } };
      }
      if (req.method === "POST" && req.url.endsWith("/work/tasks")) {
        return { status: 201, body: task };
      }
      if (
        req.method === "POST" &&
        req.url.endsWith("/work/tasks/task_001/handoff")
      ) {
        return { status: 200, body: updated };
      }
      return { status: 404, body: { status: "error", code: "NOT_FOUND" } };
    });
    const api = createAskWorkApi({
      fetchImpl,
      readCsrf: () => "csrf-preview-token",
    });
    const listed = await api.listWorkTasks();
    expect(listed[0].item_id).toBe("task_001");
    expect(listed[0].status).toBe("OPEN");

    const created = await api.createWorkTask({
      title: "Review attendance follow-up",
      note: "Internal only",
      thread_id: "thr_001",
    });
    expect(created.title).toBe("Review attendance follow-up");
    const createCall = calls[1];
    expect(JSON.parse(createCall.body ?? "{}")).toEqual({
      title: "Review attendance follow-up",
      source: "workspace",
      note: "Internal only",
      thread_id: "thr_001",
    });
    expect(headerValue(createCall, "X-CSRF-Token")).toBe("csrf-preview-token");

    const handed = await api.handoffWorkTask("task_001", {
      to_owner_id: "actor_002",
      reason: "Shifted to cover lead",
    });
    expect(handed.owner_id).toBe("actor_002");
    const handoffCall = calls[2];
    expect(JSON.parse(handoffCall.body ?? "{}")).toEqual({
      to_owner_id: "actor_002",
      reason: "Shifted to cover lead",
    });
    expect(handoffCall.credentials).toBe("include");
  });

  it("rejects malformed payloads with a plain invalid-response error", async () => {
    const { fetchImpl } = makeFetch(() => ({
      status: 200,
      body: { threads: "not-an-array" },
    }));
    const api = createAskWorkApi({ fetchImpl });
    await expect(api.listThreads()).rejects.toMatchObject({
      code: "INVALID_RESPONSE",
    });
  });
});

describe("Ask & Work SSE parsing and resume", () => {
  it("parses chunked SSE frames and resumes from Last-Event-ID", () => {
    const stream = [
      "id: 1\nevent: thread.created\ndata: {\"thread_id\":\"thr_001\",\"mode\":\"chat_research\",\"title\":\"Attendance review\"}\n\n",
      "id: 2\nevent: message\ndata: {\"thread_id\":\"thr_001\",\"message_id\":\"msg_002\",\"role\":\"assistant\",\"content\":\"Summary ready\",\"duration_ms\":1200}\n\n",
      "id: 3\nevent: output\ndata: {\"thread_id\":\"thr_001\",\"output_id\":\"out_001\",\"title\":\"Attendance report\",\"kind\":\"report\"}\n\n",
    ].join("");
    const parser = createSseParser();
    const events: SseEvent[] = [];
    for (let index = 0; index < stream.length; index += 7) {
      events.push(...parser.feed(stream.slice(index, index + 7)));
    }
    expect(events.map((event) => event.id)).toEqual(["1", "2", "3"]);
    expect(events.map((event) => event.event)).toEqual([
      "thread.created",
      "message",
      "output",
    ]);
    expect(parser.lastEventId).toBe("3");

    const resumed = parseSseText(
      "id: 4\nevent: source\ndata: {\"thread_id\":\"thr_001\",\"source_id\":\"src_001\",\"title\":\"Attendance policy\"}\n\n",
      "3",
    );
    expect(resumed.events).toHaveLength(1);
    expect(resumed.events[0].id).toBe("4");
    expect(resumed.lastEventId).toBe("4");

    const request = buildThreadEventsRequest("thr_001", { lastEventId: "2" });
    expect(request.url).toBe("/api/enterprise/v1/threads/thr_001/events");
    expect(request.headers.Accept).toBe("text/event-stream");
    expect(request.headers["Last-Event-ID"]).toBe("2");
    expect(request.lastEventId).toBe("2");

    const badResume = buildThreadEventsRequest("thr_001", {
      lastEventId: "not-a-number",
    });
    expect(badResume.headers["Last-Event-ID"]).toBeUndefined();
    expect(badResume.lastEventId).toBeNull();
  });

  it("skips malformed and incomplete frames without advancing Last-Event-ID", () => {
    const parser = createSseParser("2");
    expect(parser.feed("id: 3\nevent: message\ndata: {broken-json}\n\n")).toEqual([]);
    expect(parser.lastEventId).toBe("2");
    expect(parser.feed("id: 4\ndata: {\"ok\":true}")).toEqual([]);
    expect(parser.flush()).toEqual([]);
    expect(parser.lastEventId).toBe("2");
    // flush() discards the incomplete frame so a reconnect replays from the
    // last complete id; the next blank frame does not dispatch stale data.
    expect(parser.feed("\n\n")).toEqual([]);
    const next = parser.feed(
      "id: 4\nevent: message\ndata: {\"ok\":true}\n\n",
    );
    expect(next).toHaveLength(1);
    expect(next[0].id).toBe("4");
    expect(parser.lastEventId).toBe("4");
  });

  it("connects via fetch stream with Last-Event-ID header and supports factory injection", async () => {
    const stream = streamResponse([
      "id: 1\nevent: thread.created\ndata: {\"thread_id\":\"thr_001\",",
      "\"mode\":\"work\",\"title\":\"Work thread\"}\n\nid: 2\nevent: message\ndata: {\"thread_id\":\"thr_001\",\"message_id\":\"msg_001\",\"role\":\"assistant\",",
      "\"content\":\"Prepared for review\"}\n\n",
    ]);
    const requests: RecordedRequest[] = [];
    const fetchImpl: AskWorkFetch = async (input, init) => {
      requests.push({
        url: input,
        method: init?.method ?? "GET",
        headers: { ...(init?.headers as Record<string, string>) },
        credentials: init?.credentials,
      });
      return stream;
    };
    const received: SseEvent[] = [];
    await new Promise<void>((resolve) => {
      connectThreadEvents({
        threadId: "thr_001",
        lastEventId: "1",
        fetchImpl,
        handlers: {
          onEvent: (event) => received.push(event),
          onClose: () => resolve(),
        },
      });
    });
    expect(requests[0].url).toBe(
      "/api/enterprise/v1/threads/thr_001/events",
    );
    expect(requests[0].headers.Accept).toBe("text/event-stream");
    expect(requests[0].headers["Last-Event-ID"]).toBe("1");
    expect(requests[0].credentials).toBe("include");
    expect(received.map((event) => event.id)).toEqual(["1", "2"]);
    expect(received[1].event).toBe("message");

    const captured: {
      url?: string;
      lastEventId?: string | null;
      headers?: Record<string, string>;
      closed: boolean;
    } = { closed: false };
    const connection = connectThreadEvents({
      threadId: "thr_001",
      lastEventId: 2,
      eventSourceFactory: (url, options) => {
        captured.url = url;
        captured.lastEventId = options.lastEventId;
        captured.headers = options.headers;
        return {
          close: () => {
            captured.closed = true;
          },
        };
      },
      handlers: { onEvent: () => {} },
    });
    connection.close();
    expect(captured.url).toBe("/api/enterprise/v1/threads/thr_001/events");
    expect(captured.lastEventId).toBe("2");
    expect(captured.headers?.["Last-Event-ID"]).toBe("2");
    expect(captured.closed).toBe(true);
  });

  it("merges SSE events idempotently and derives worked-for traces", () => {
    let thread = makeThread();
    const messageEvent: SseEvent = {
      id: "2",
      event: "message",
      data: {
        thread_id: "thr_001",
        message_id: "msg_002",
        role: "assistant",
        content: "Summary ready",
        duration_ms: 1200,
        tool_trace: [
          { tool_name: "work_queue.propose", kind: "propose", status: "completed" },
        ],
      },
    };
    thread = applySseEvent(thread, messageEvent);
    const afterFirst = thread;
    thread = applySseEvent(thread, messageEvent);
    expect(thread).toBe(afterFirst);
    expect(thread.messages).toHaveLength(1);
    expect(thread.messages[0].message_id).toBe("msg_002");

    thread = applySseEvent(thread, {
      id: "3",
      event: "output",
      data: {
        thread_id: "thr_001",
        output_id: "out_001",
        title: "Attendance report",
        kind: "report",
      },
    });
    thread = applySseEvent(thread, {
      id: "4",
      event: "output",
      data: {
        thread_id: "thr_001",
        output_id: "out_001",
        title: "Attendance report",
        kind: "report",
      },
    });
    expect(thread.outputs).toHaveLength(1);

    thread = applySseEvent(thread, {
      id: "5",
      event: "source",
      data: {
        thread_id: "thr_001",
        source_id: "src_001",
        title: "Attendance policy",
        kind: "policy",
      },
    });
    const otherThreadEvent: SseEvent = {
      id: "6",
      event: "message",
      data: {
        thread_id: "thr_other",
        message_id: "msg_999",
        role: "assistant",
        content: "Not this thread",
      },
    };
    const beforeOther = thread;
    thread = applySseEvent(thread, otherThreadEvent);
    expect(thread).toBe(beforeOther);
    expect(thread.sources).toHaveLength(1);

    const merged = mergeThreadEvents(thread, [messageEvent]);
    expect(merged.lastEventId).toBe("2");
    expect(merged.thread.messages).toHaveLength(1);

    expect(durationFromEvent(messageEvent)).toBe(1200);
    expect(traceSummary(thread.messages[0], null, "en")).toBe("Worked for 1.2s");
    expect(traceSummary(thread.messages[0], null, "ar")).toContain("استغرق العمل");
  });
});

describe("Ask & Work uploads", () => {
  it("validates type and size and always carries the client-side PII warning", () => {
    expect(UPLOAD_ACCEPT).toContain(".pdf");
    const ready = validateUpload(
      { name: "attendance.pdf", size: 2048, type: "application/pdf" },
      "en",
    );
    expect(ready.ok).toBe(true);
    expect(ready.code).toBe("READY");
    expect(ready.message).toContain("not uploaded");
    expect(ready.piiWarning.toLowerCase()).toContain("personal information");

    const arabic = validateUpload(
      { name: "attendance.pdf", size: 2048, type: "application/pdf" },
      "ar",
    );
    expect(arabic.piiWarning).toContain("المعلومات الشخصية");

    const tooLarge = validateUpload(
      {
        name: "scan.png",
        size: MAX_UPLOAD_BYTES + 1,
        type: "image/png",
      },
      "en",
    );
    expect(tooLarge.ok).toBe(false);
    expect(tooLarge.code).toBe("TOO_LARGE");
    expect(tooLarge.message).toContain("10 MB");

    const wrongType = validateUpload(
      { name: "notes.txt", size: 100, type: "text/plain" },
      "en",
    );
    expect(wrongType.ok).toBe(false);
    expect(wrongType.code).toBe("UNSUPPORTED_TYPE");

    const empty = validateUpload(
      { name: "empty.pdf", size: 0, type: "application/pdf" },
      "en",
    );
    expect(empty.ok).toBe(false);
    expect(empty.code).toBe("EMPTY");

    const pathFile = validateUpload(
      { name: "../../hidden/scan.pdf", size: 100, type: "application/pdf" },
      "en",
    );
    expect(pathFile.name).toBe("scan.pdf");
    expect(uploadAvailabilityMessage("en").toLowerCase()).toContain("isn't connected");
    expect(uploadAvailabilityMessage("en").toLowerCase()).toContain("nothing is sent");
    expect(uploadAvailabilityMessage("ar")).toContain("غير متصل");
  });
});

describe("Ask & Work component rendering", () => {
  it("renders the initial surface with plain loading copy and no network call", () => {
    let called = false;
    const html = renderToStaticMarkup(
      createElement(AskWorkSurface, {
        actor: ACTOR,
        locale: "en",
        fetchImpl: async () => {
          called = true;
          throw new Error("no network in tests");
        },
      }),
    );
    expect(called).toBe(false);
    expect(html).toContain('class="alan-askwork"');
    expect(html).toContain('dir="ltr"');
    expect(html).toContain("Loading conversations");
    expect(html).toContain("Chat / Research");
    expect(html).toContain("Work");
    expect(html).not.toContain("NO_EVIDENCE");
  });

  it("renders loaded history, project spaces, messages, citations, outputs, trace and read-only approvals", () => {
    const thread = makeThread({
      project_id: "attendance-review",
      messages: [
        makeMessage({
          message_id: "msg_001",
          role: "user",
          content: "Summarise attendance for the week",
        }),
        makeMessage({
          message_id: "msg_002",
          role: "assistant",
          content: "Attendance is steady across the checked sections.",
          citations: [
            {
              source: "School attendance policy",
              revision: "2026.1",
              effective_date: "2026-09-01",
              clause_id: "3.2",
            },
          ],
          evidence_ids: ["ev_001", "ev_002"],
          approval_ids: ["apr_001"],
          tool_trace: [
            {
              tool_name: "work_queue.propose",
              kind: "propose",
              status: "completed",
            },
          ],
          follow_ups: ["Show the weekly trend"],
          duration_ms: 1200,
        }),
      ],
      outputs: [
        {
          output_id: "out_001",
          title: "Attendance review",
          kind: "report",
          evidence_ids: ["ev_002"],
          created_at: "2026-12-10T11:00:00+04:00",
        },
      ],
      sources: [
        {
          source_id: "src_001",
          kind: "policy",
          ref: "policy_ref_001",
          title: "Attendance policy",
          as_of: "2026-12-01T09:00:00+04:00",
        },
      ],
      approval_ids: ["apr_002"],
    });
    const html = renderView({
      threads: [thread, makeThread({ thread_id: "thr_002", title: "Weekly research", project_id: null })],
      threadsState: "ready",
      activeThreadId: "thr_001",
      thread,
      threadState: "ready",
      mode: "chat_research",
      sseState: "open",
    });
    expect(html).toContain("attendance-review");
    expect(html).toContain("No project");
    expect(html).toContain("Attendance follow-up review");
    expect(html).toContain("Summarise attendance for the week");
    expect(html).toContain("Worked for 1.2s");
    expect(html).toContain("Sources cited in this answer");
    expect(html).toContain("Clause: 3.2");
    expect(html).toContain("Attendance policy");
    expect(html).toContain("Attendance review");
    expect(html).toContain("Show the weekly trend");
    expect(html).toContain("Live updates connected");
    expect(html).toContain('data-worked-for="Worked for 1.2s"');

    const approvalBlock = excerpt(html, 'data-approval-id="apr_001"', "</div>");
    expect(approvalBlock).toContain('data-readonly="true"');
    expect(approvalBlock).toContain("Waiting for named approval");
    expect(approvalBlock).not.toContain("<button");
    expect(html).not.toContain(">Approve<");
    expect(html).not.toContain(">Execute<");
    expect(html).not.toContain(">Reject<");
    expect(html).not.toContain(">Send now<");

    // Source and citation panels are deduped and safe.
    const sourceViews = buildSourceViews(thread, "en");
    expect(sourceViews.length).toBeGreaterThanOrEqual(2);
    const withDuplicateCitation: WorkspaceThread = {
      ...thread,
      messages: thread.messages.map((message) =>
        message.message_id === "msg_002"
          ? { ...message, citations: [...(message.citations ?? []), ...(message.citations ?? [])] }
          : message,
      ),
    };
    expect(buildSourceViews(withDuplicateCitation, "en")).toHaveLength(
      sourceViews.length,
    );
  });

  it("distinguishes Chat/Research and Work modes and renders work tasks and handoff", () => {
    const chatHtml = renderView({
      mode: "chat_research",
      threadsState: "ready",
      threads: [],
    });
    expect(chatHtml).toContain('data-mode="chat_research"');
    expect(modeButtonTag(chatHtml, "chat_research")).toContain('aria-pressed="true"');
    expect(modeButtonTag(chatHtml, "work")).toContain('aria-pressed="false"');
    expect(chatHtml).toContain("Work tasks are available in Work mode.");
    expect(chatHtml).toContain("Read-only questions and research.");

    const task = makeTask({
      decision_log: [
        { sequence: 1, event: "created" },
        { sequence: 2, event: "handoff", note: "Shifted to cover lead" },
      ],
    });
    const workHtml = renderView({
      mode: "work",
      threadsState: "ready",
      threads: [],
      tasks: [task],
      tasksState: "ready",
    });
    expect(workHtml).toContain('data-mode="work"');
    expect(modeButtonTag(workHtml, "work")).toContain('aria-pressed="true"');
    expect(modeButtonTag(workHtml, "chat_research")).toContain('aria-pressed="false"');
    expect(workHtml).toContain("Stage an internal follow-up task only");
    expect(workHtml).toContain("Review attendance follow-up");
    expect(workHtml).toContain("Open · 2 recorded steps");
    expect(workHtml).toContain("Handed off · Shifted to cover lead");
    expect(workHtml).toContain("Hand off task");
    expect(workHtml).toContain("Handoff records an internal ownership change");
    expect(workHtml).toContain('data-task-status="OPEN"');
    expect(workHtml).not.toContain(">OPEN<");
    expect(workHtml).toContain("You");
    expect(workHtml).toContain("Add internal task");
    expect(workHtml).not.toContain(">Approve<");
    expect(workHtml).not.toContain(">Execute<");

    const projects = deriveProjects(
      [
        makeThread({ thread_id: "thr_b", title: "Beta", project_id: "attendance" }),
        makeThread({ thread_id: "thr_a", title: "Alpha", project_id: null }),
      ],
      "en",
    );
    expect(projects.map((group) => group.label)).toEqual([
      "attendance",
      "No project",
    ]);
  });

  it("renders plain refusal and offline states without bare machine codes", () => {
    const refusal = buildRefusalNotice(
      "NO_EVIDENCE",
      "NO_EVIDENCE",
      ["A connected school dataset"],
      ["Connect school records and try again"],
      "en",
    );
    const refusalHtml = renderView({
      mode: "chat_research",
      threadsState: "ready",
      refusal,
    });
    expect(refusalHtml).toContain('data-refusal-code="NO_EVIDENCE"');
    expect(refusalHtml).toContain("I can&#x27;t answer that yet");
    expect(refusalHtml).toContain("What&#x27;s missing");
    expect(refusalHtml).toContain("A connected school dataset");
    expect(refusalHtml).toContain("Connect school records and try again");
    expect(refusalHtml).not.toContain(">NO_EVIDENCE<");
    expect(refusalHtml.replace(/data-refusal-code="[^"]*"/g, "")).not.toContain(
      "NO_EVIDENCE",
    );

    const offlineHtml = renderView({
      mode: "chat_research",
      threadsState: "ready",
      sendError: new AskWorkApiError("OFFLINE", 0),
    });
    expect(offlineHtml).toContain('data-state="send-error"');
    expect(offlineHtml.toLowerCase()).toContain("offline");
    expect(offlineHtml).not.toContain(">OFFLINE<");
  });

  it("renders loading, empty and error states honestly", () => {
    const loadingHtml = renderView({ threadsState: "loading" });
    expect(loadingHtml).toContain("Loading conversations");

    const emptyHtml = renderView({ threadsState: "ready", threads: [] });
    expect(emptyHtml).toContain("No conversations yet");
    expect(emptyHtml).toContain("Start a conversation");

    const errorHtml = renderView({
      threadsState: "error",
      threadsError: new AskWorkApiError("NETWORK_ERROR", 0),
    });
    expect(errorHtml).toContain("I can&#x27;t reach the school service right now");
    expect(errorHtml).toContain("Try again");
    expect(errorHtml).not.toContain(">NETWORK_ERROR<");

    const thread = makeThread();
    const threadErrorHtml = renderView({
      threadsState: "ready",
      threads: [thread],
      activeThreadId: "thr_001",
      threadState: "error",
      threadError: new AskWorkApiError("FORBIDDEN", 403),
    });
    expect(threadErrorHtml).toContain("Your role or scope does not allow");
    expect(threadErrorHtml).toContain("Try again");
    expect(threadErrorHtml).not.toContain(">FORBIDDEN<");
  });

  it("renders Arabic with RTL direction and localized controls", () => {
    const html = renderView({
      locale: "ar",
      mode: "chat_research",
      threadsState: "ready",
      threads: [],
    });
    expect(html).toContain('lang="ar"');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain('data-locale="ar"');
    expect(html).toContain('data-dir="rtl"');
    expect(html).toContain("اطرح أسئلة أو جهّز عملاً");
    expect(html).toContain("محادثة / بحث");
    expect(html).toContain("العمل");
    expect(html).not.toContain("NO_EVIDENCE");

    const surfaceHtml = renderToStaticMarkup(
      createElement(AskWorkSurface, { actor: ACTOR, locale: "ar" }),
    );
    expect(surfaceHtml).toContain('dir="rtl"');
    expect(surfaceHtml).toContain("جارٍ تحميل المحادثات");
  });

  it("shows upload PII warnings, previews and honest storage-unavailable copy", () => {
    const valid = validateUpload(
      { name: "attendance.pdf", size: 2048, type: "application/pdf" },
      "en",
    );
    const invalid = validateUpload(
      { name: "notes.txt", size: 100, type: "text/plain" },
      "en",
    );
    const html = renderView({
      threadsState: "ready",
      uploads: [valid, invalid],
    });
    expect(html).toContain('data-upload-pii="warning"');
    expect(html).toContain("personal information");
    expect(html).toContain('data-upload-available="false"');
    expect(html).toContain("isn&#x27;t connected to school storage");
    expect(html).toContain("attendance.pdf");
    expect(html).toContain("notes.txt");
    expect(html).toContain('data-upload-ok="true"');
    expect(html).toContain('data-upload-ok="false"');
    expect(html).toContain("Ready for review (not uploaded).");
    expect(html).toContain("That file type isn&#x27;t supported");
  });

  it("shows @mention and slash-command hints", () => {
    const base = renderView({ threadsState: "ready" });
    expect(base).toContain('data-hint="base"');
    expect(base).toContain("Mention people or teams with @");
    const mention = renderView({
      threadsState: "ready",
      composer: "Please ask @attendance team",
    });
    expect(mention).toContain('data-hint="mention"');
    expect(mention).toContain("Mention hint");
    const slash = renderView({
      threadsState: "ready",
      composer: "/weekly summary",
    });
    expect(slash).toContain('data-hint="slash"');
    expect(slash).toContain("Command hint");
  });

  it("keeps secrets, PII and demo/fixture text out of rendered markup", () => {
    const thread = makeThread({
      messages: [
        makeMessage({
          message_id: "msg_001",
          role: "assistant",
          content: "Attendance is steady across the checked sections.",
          duration_ms: 800,
        }),
      ],
    });
    const html = renderView({
      threads: [thread],
      threadsState: "ready",
      activeThreadId: "thr_001",
      thread,
      threadState: "ready",
    });
    expect(html).not.toMatch(/synthetic/i);
    expect(html).not.toMatch(/@example\./i);
    expect(html).not.toMatch(/\+971|05\d{8}/);
    expect(html).not.toContain("csrf-preview-token");
    expect(html).not.toMatch(/eyJ[A-Za-z0-9_-]{10,}/);
    expect(html).not.toContain("NO_EVIDENCE");
  });
});


describe("Ask & Work SSE completion state", () => {
  it("reports a completed finite stream as up to date, not reconnecting", () => {
    const en = liveStateLabel("synced", "en");
    const ar = liveStateLabel("synced", "ar");
    expect(en).toBe("Up to date");
    expect(en.toLowerCase()).not.toContain("reconnect");
    expect(ar).not.toContain("إعادة الاتصال");
    expect(en).not.toBe(liveStateLabel("reconnecting", "en"));
  });
});
