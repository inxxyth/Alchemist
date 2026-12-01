import { describe, expect, it } from "vitest";
import {
  blocksOf,
  chatReducer,
  followUpKeysFor,
  formatAsOf,
  initialChatState,
  isStale,
  parseSseBuffer,
  planRows,
  subagentsOf,
  pillDetail,
  pillLabel,
  cancelledOf,
  clarificationOf,
  refusalOf,
  runProgress,
  runStatusText,
  runStatusTone,
  shortHash,
  threadLabel,
  upsertMessage,
  type AnswerBlock,
  type ChatMessage,
  type ChatRun,
  type ChatState,
  type EvidencePill,
} from "./chat";

function message(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    message_id: "m1",
    thread_id: "t1",
    role: "assistant",
    content: "Grade 7 has 3 active student(s).",
    evidence: [],
    blocks: [],
    created_at: "2026-11-13T06:30:00+00:00",
    ...overrides,
  };
}

function run(overrides: Partial<ChatRun> = {}): ChatRun {
  return {
    run_id: "r1",
    status: "RUNNING",
    intent: "roster",
    ...overrides,
  };
}

function apply(state: ChatState, ...events: Parameters<typeof chatReducer>[1][]) {
  return events.reduce(chatReducer, state);
}

describe("chat reducer", () => {
  it("appends a new message", () => {
    const state = chatReducer(initialChatState, {
      type: "message",
      message: message(),
    });
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0].message_id).toBe("m1");
  });

  it("replaces a message with the same id instead of duplicating it", () => {
    const first = message({ content: "pending" });
    const second = message({ content: "answered" });
    const state = apply(
      initialChatState,
      { type: "message", message: first },
      { type: "message", message: second },
    );
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0].content).toBe("answered");
  });

  it("resets to the server's transcript", () => {
    const state = apply(
      initialChatState,
      { type: "message", message: message() },
      {
        type: "reset",
        messages: [message({ message_id: "m2" }), message({ message_id: "m3" })],
        run: run({ status: "SUCCEEDED" }),
      },
    );
    expect(state.messages.map((item) => item.message_id)).toEqual(["m2", "m3"]);
    expect(state.run?.status).toBe("SUCCEEDED");
    expect(state.done).toBe(false);
  });

  it("replays a reconnect without duplicating messages", () => {
    // The client reconnects with its last cursor; the server may still resend
    // a message the client already rendered. The reducer must converge.
    const question = message({
      message_id: "q1",
      content: "question",
      role: "user",
    });
    const answered = message({ content: "answered" });
    const state = apply(
      initialChatState,
      { type: "message", message: question },
      { type: "message", message: answered },
      { type: "message", message: answered },
      { type: "reset", messages: [question, answered], run: null },
      { type: "message", message: answered },
    );
    expect(state.messages).toHaveLength(2);
    expect(state.messages.map((item) => item.message_id)).toEqual(["q1", "m1"]);
  });

  it("replaces the run status and marks the stream done", () => {
    const state = apply(
      initialChatState,
      { type: "run", run: run() },
      { type: "run", run: run({ status: "SUCCEEDED" }) },
      { type: "done" },
    );
    expect(state.run?.status).toBe("SUCCEEDED");
    expect(state.done).toBe(true);
  });

  it("surfaces a stream error without dropping the transcript", () => {
    const state = apply(
      initialChatState,
      { type: "message", message: message() },
      { type: "error", message: "network" },
    );
    expect(state.messages).toHaveLength(1);
    expect(state.error).toBe("network");
  });

  it("ignores malformed messages and events", () => {
    const state = apply(
      initialChatState,
      { type: "message", message: { message_id: "x" } as ChatMessage },
      { type: "unknown" } as never,
    );
    expect(state.messages).toEqual([]);
  });
});

describe("SSE parsing", () => {
  it("parses a complete frame", () => {
    const { events, rest } = parseSseBuffer(
      'event: message\ndata: {"message_id":"m1","thread_id":"t1","role":"assistant","content":"hi"}\n\n',
    );
    expect(rest).toBe("");
    expect(events).toEqual([
      {
        type: "message",
        message: {
          message_id: "m1",
          thread_id: "t1",
          role: "assistant",
          content: "hi",
        },
      },
    ]);
  });

  it("keeps an unfinished frame in the buffer", () => {
    const { events, rest } = parseSseBuffer("event: done\ndata: {}");
    expect(events).toEqual([]);
    expect(rest).toBe("event: done\ndata: {}");
  });

  it("handles a frame split across chunks", () => {
    const first = parseSseBuffer('event: run\ndata: {"run_id":"r1","sta');
    expect(first.events).toEqual([]);
    const second = parseSseBuffer(`${first.rest}tus":"SUCCEEDED"}\n\n`);
    expect(second.events).toEqual([
      { type: "run", run: { run_id: "r1", status: "SUCCEEDED" } },
    ]);
  });

  it("handles CRLF, comments and blank keep-alives", () => {
    const { events } = parseSseBuffer(
      ": keep-alive\r\n\r\nevent: done\r\ndata: {\"reason\":\"TIMEOUT\"}\r\n\r\n",
    );
    expect(events).toEqual([{ type: "done", reason: "TIMEOUT" }]);
  });

  it("drops a malformed data frame without killing the stream", () => {
    const { events } = parseSseBuffer(
      'event: message\ndata: {not json}\n\nevent: done\ndata: {}\n\n',
    );
    expect(events).toEqual([{ type: "done", reason: undefined }]);
  });

  it("parses a reset frame with messages and a run", () => {
    const { events } = parseSseBuffer(
      'event: reset\ndata: {"messages":[{"message_id":"m1","thread_id":"t1","role":"user","content":"q"}],"run":{"run_id":"r1","status":"RUNNING"}}\n\n',
    );
    const event = events[0];
    expect(event.type).toBe("reset");
    if (event.type === "reset") {
      expect(event.messages).toHaveLength(1);
      expect(event.run?.status).toBe("RUNNING");
    }
  });
});

describe("evidence formatting", () => {
  const version = "sha256:" + "a".repeat(64);

  it("labels a roster pill with its grade and row count", () => {
    const pill: EvidencePill = {
      kind: "roster",
      source: "students",
      row_count: 3,
      grade_level: 7,
      as_of: "2026-11-13T02:30:00Z",
      query_hash: "abc123",
      policy_pack_version: version,
    };
    expect(pillLabel(pill)).toBe("Grade 7 · 3 rows");
    const detail = pillDetail(pill);
    expect(detail).toContain("students");
    expect(detail).toContain("as of 13 Nov 06:30 GST");
    expect(detail).toContain("hash abc123");
    expect(detail).toContain("pack sha256:aaaaaaaaaaaa…");
  });

  it("labels a policy pill with the clause and shows the pack version", () => {
    const pill: EvidencePill = {
      kind: "policy",
      source: "uae_attendance_policy_2025_2026.md",
      clause_id: "uae_attendance_policy_2025_2026.md:4",
      clause_number: "4",
      policy_title: "UAE Attendance Policy",
      policy_pack_version: version,
    };
    expect(pillLabel(pill)).toBe("Clause 4");
    const detail = pillDetail(pill);
    expect(detail).toContain("UAE Attendance Policy");
    expect(detail).toContain("sha256:aaaaaaaaaaaa…");
  });

  it("never invents a count for a missing row_count", () => {
    expect(pillLabel({ kind: "roster" })).toBe("Roster · count");
    expect(pillLabel({ kind: "attendance", effective_days: 1 })).toBe(
      "Attendance · 1 effective day",
    );
    expect(pillLabel({ kind: "graph" })).toBe("Graph path");
  });

  it("detects a refusal and a cancellation", () => {
    const refused = message({
      evidence: [
        { kind: "refusal", code: "NO_EVIDENCE", reason: "No active students" },
      ],
    });
    expect(refusalOf(refused)?.code).toBe("NO_EVIDENCE");
    expect(cancelledOf(refused)).toBeNull();

    const stopped = message({
      evidence: [{ kind: "cancelled", code: "CANCELLED", reason: "Stopped" }],
    });
    expect(cancelledOf(stopped)?.code).toBe("CANCELLED");
    expect(refusalOf(stopped)).toBeNull();

    expect(refusalOf(message())).toBeNull();

    const clarify = message({
      content: "Which week should I use?",
      evidence: [{ kind: "clarification", code: "NEEDS_INPUT",
                   reason: "Which week should I use?" }],
    });
    expect(clarificationOf(clarify)?.code).toBe("NEEDS_INPUT");
    expect(clarificationOf(message())).toBeNull();
  });

  it("shortens a pack hash without hiding its prefix", () => {
    expect(shortHash(version)).toBe("sha256:aaaaaaaaaaaa…");
    expect(shortHash("v1")).toBe("v1");
    expect(shortHash(undefined)).toBe("");
  });
});

describe("answer blocks", () => {
  const metric: AnswerBlock = {
    kind: "metric",
    label: "Grade 7 students",
    value: 3,
    unit: "students",
    source: "students",
    as_of: "2026-11-13T02:30:00Z",
  };

  it("keeps every well-formed block kind", () => {
    const blocks: AnswerBlock[] = [
      metric,
      {
        kind: "table",
        title: "Attendance by escalation stage",
        columns: ["Stage", "Students"],
        rows: [["DAY_1", 2]],
      },
      {
        kind: "clause",
        clause_id: "uae_attendance_policy_2025_2026.md:4",
        clause_number: "4",
        title: "UAE Attendance Policy",
        policy_pack_version: "sha256:" + "a".repeat(64),
      },
      {
        kind: "graph",
        path: "Student→RiskFlag→Standard→Policy",
        path_count: 2,
        risk_type: "CHRONIC_ABSENCE",
      },
    ];
    expect(blocksOf(message({ blocks }))).toHaveLength(4);
  });

  it("drops a malformed block instead of rendering a half-empty card", () => {
    const blocks = [
      metric,
      { kind: "metric", label: "No value" },
      { kind: "table", columns: ["Stage"] },
      { kind: "clause", title: "No clause id" },
      { kind: "graph", path_count: 2 },
      { kind: "unknown", label: "Mystery" },
      null,
      "metric",
    ] as unknown as AnswerBlock[];
    const kept = blocksOf(message({ blocks }));
    expect(kept).toHaveLength(1);
    expect(kept[0].kind).toBe("metric");
  });

  it("returns no blocks for a message that has none", () => {
    expect(blocksOf(message())).toEqual([]);
    // A refusal carries none: the legacy shape without the field is safe too.
    const legacy = { ...message(), blocks: undefined } as unknown as ChatMessage;
    expect(blocksOf(legacy)).toEqual([]);
  });
});

describe("status and staleness", () => {
  it("maps every run status to a label and a tone", () => {
    expect(runStatusText("RUNNING")).toBe("Running");
    expect(runStatusText("SUCCEEDED")).toBe("Answered");
    expect(runStatusText("REFUSED")).toBe("Refused");
    expect(runStatusText("CANCELLED")).toBe("Stopped");
    expect(runStatusText("FAILED")).toBe("Stopped before an answer");
    expect(runStatusText("NEEDS_INPUT")).toBe("Needs input");
    expect(runStatusText(null)).toBe("Ready");
    expect(runStatusTone("SUCCEEDED")).toBe("good");
    expect(runStatusTone("RUNNING")).toBe("warning");
    expect(runStatusTone("REFUSED")).toBe("critical");
  });

  it("shows step progress only while the run is active", () => {
    expect(runProgress(null)).toBeNull();
    expect(runProgress(run({ status: "SUCCEEDED" }))).toBeNull();
    expect(runProgress(run({ status: "REFUSED" }))).toBeNull();

    const planning = runProgress(run({ status: "PLANNING", plan: [] }));
    expect(planning).toEqual({ current: 0, total: 0, tool: null });

    const planned = runProgress(
      run({
        status: "RUNNING",
        plan: [
          { step: 1, tool: "roster.query" },
          { step: 2, tool: "risk.scan" },
          { step: 3, tool: "policy.lookup" },
        ],
      }),
    );
    expect(planned).toEqual({
      current: 1,
      total: 3,
      tool: "roster.query",
    });

    const midway = runProgress(
      run({
        status: "RUNNING",
        plan: [
          { step: 1, tool: "roster.query" },
          { step: 2, tool: "risk.scan" },
          { step: 3, tool: "policy.lookup" },
        ],
        steps: [
          { step_no: 1, phase: "PLAN", status: "EXECUTED" },
          { step_no: 2, phase: "ACT", tool: "roster.query",
            status: "EXECUTED" },
          { step_no: 3, phase: "OBSERVE", tool: "roster.query",
            status: "EXECUTED" },
        ],
      }),
    );
    expect(midway).toEqual({
      current: 2,
      total: 3,
      tool: "risk.scan",
    });

    const complete = runProgress(
      run({
        status: "RUNNING",
        plan: [
          { step: 1, tool: "roster.query" },
          { step: 2, tool: "risk.scan" },
        ],
        steps: [
          { step_no: 1, phase: "PLAN", status: "EXECUTED" },
          { step_no: 2, phase: "ACT", tool: "roster.query",
            status: "EXECUTED" },
          { step_no: 3, phase: "ACT", tool: "risk.scan",
            status: "EXECUTED" },
        ],
      }),
    );
    expect(complete).toEqual({
      current: 2,
      total: 2,
      tool: "risk.scan",
    });
  });

  it("renders an invalid timestamp as an em dash, never NaN", () => {
    expect(formatAsOf(null)).toBe("—");
    expect(formatAsOf("not-a-date")).toBe("—");
    expect(formatAsOf("2026-11-13T02:30:00Z")).toBe("13 Nov 06:30 GST");
  });

  it("treats a missing as-of as stale and a fresh one as current", () => {
    const now = Date.parse("2026-11-13T12:00:00Z");
    expect(isStale(undefined, now)).toBe(true);
    expect(isStale("not-a-date", now)).toBe(true);
    expect(isStale("2026-11-13T11:00:00Z", now)).toBe(false);
    expect(isStale("2026-11-10T11:00:00Z", now)).toBe(true);
  });

  it("falls back to a real sentence for an untitled thread", () => {
    expect(
      threadLabel({
        thread_id: "t1",
        title: "  ",
        status: "ACTIVE",
      }),
    ).toBe("New conversation");
  });

  it("appends without mutating the input array", () => {
    const original = [message()];
    const next = upsertMessage(original, message({ message_id: "m2" }));
    expect(original).toHaveLength(1);
    expect(next).toHaveLength(2);
  });
});

describe("workspace helpers", () => {
  it("pairs a direct plan with ACT trace rows by order", () => {
    const rows = planRows(run({
      status: "RUNNING",
      plan: [
        { step: 1, tool: "roster.query", why: "Count" },
        { step: 2, tool: "risk.scan", why: "Scan" },
        { step: 3, tool: "attendance.classify", why: "Measure" },
      ],
      steps: [
        { step_no: 2, phase: "ACT", tool: "roster.query", status: "EXECUTED" },
        { step_no: 5, phase: "ACT", tool: "risk.scan", status: "REFUSED" },
      ],
    }));
    expect(rows.map((row) => row.status)).toEqual([
      "EXECUTED",
      "REFUSED",
      "PENDING",
    ]);
  });

  it("pairs a specialist plan with SUBAGENT rows", () => {
    const rows = planRows(run({
      status: "SUCCEEDED",
      plan: [
        { step: 1, tool: "subagent.data", why: "Baseline" },
        { step: 2, tool: "subagent.clinic", why: "Clinic" },
        { step: 3, tool: "subagent.ops", why: "Staffing" },
      ],
      steps: [
        { step_no: 1, phase: "ROUTE", tool: "concierge", status: "EXECUTED" },
        { step_no: 2, phase: "SUBAGENT", tool: "subagent.data", status: "EXECUTED" },
        { step_no: 3, phase: "SUBAGENT", tool: "subagent.clinic", status: "EXECUTED" },
        { step_no: 4, phase: "SUBAGENT", tool: "subagent.ops", status: "ERROR" },
        { step_no: 5, phase: "SYNTHESIS", tool: "concierge.synthesis", status: "EXECUTED" },
      ],
    }));
    expect(rows.map((row) => row.status)).toEqual([
      "EXECUTED",
      "EXECUTED",
      "ERROR",
    ]);
  });

  it("returns no plan rows when there is no plan", () => {
    expect(planRows(null)).toEqual([]);
    expect(planRows(run())).toEqual([]);
  });

  it("normalises subagent rows and drops malformed ones", () => {
    const rows = subagentsOf(run({
      subagents: [
        { run_id: "c1", agent_name: "data", status: "SUCCEEDED" },
        { agent_name: "broken" } as never,
      ],
    }));
    expect(rows).toHaveLength(1);
    expect(rows[0].agent_name).toBe("data");
    expect(subagentsOf(null)).toEqual([]);
  });

  it("offers deterministic follow-ups per intent", () => {
    expect(followUpKeysFor("clinic")).toEqual(["clinic", "attendance"]);
    expect(followUpKeysFor("grading")).toEqual(["grading", "brief"]);
    expect(followUpKeysFor("approvals")).toEqual(["approvals", "roi"]);
    expect(followUpKeysFor("unknown-intent")).toEqual(["brief"]);
  });
});
