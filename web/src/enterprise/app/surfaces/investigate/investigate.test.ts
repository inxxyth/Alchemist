import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { SessionActor } from "../../session";
import {
  AiInvestigationSection,
  InvestigateApiError,
  InvestigationDetail,
  InvestigationList,
  InvestigationRefusal,
  InvestigateSurface,
  PolicyResultCard,
  RecordsResultCard,
  createInvestigationApi,
} from "./InvestigateSurface";

const actor: SessionActor = {
  actorId: "syn-actor-investigate-1",
  actorType: "staff",
  groupId: "syn-group-1",
  schoolId: "syn-school-1",
  roles: ["principal"],
  scopes: ["school:syn-school-1"],
};

function artifactFor(topic: string) {
  return {
    artifact_id: `art-${topic}`,
    version: "1.0",
    topic,
    title: `Synthetic ${topic} investigation`,
    status: "ready",
    trigger_source: "human_question",
    created_at: "2026-12-18T08:00:00+00:00",
    as_of: "2026-12-18T08:00:00+00:00",
    scope: { grade: "8" },
    assumptions: ["Synthetic scope assumption"],
    metric_definitions: [
      {
        metric_id: "attendance_rate",
        version: "1.0",
        title: "Attendance rate",
        definition: "present / expected",
        unit: "ratio",
        aggregation: "weighted_mean",
        required_entities: ["AttendanceSession"],
      },
    ],
    data_quality: [
      {
        code: "DQ_SYNTHETIC",
        severity: "low",
        dataset: topic,
        message: `Synthetic ${topic} data caveat`,
        remediation: "Recheck source sync",
        affected_scope: {},
      },
    ],
    decompositions: [
      {
        id: "kpi",
        kind: "kpi_tiles",
        title: "Key figures",
        data: {
          tiles: [
            { label: `${topic} rate`, value: 0.9, unit: "ratio", evidence_id: "ev-1" },
          ],
        },
      },
      {
        id: "drivers",
        kind: "driver_bars",
        title: "Drivers",
        data: {
          bars: [
            { label: "Section 8B", value: -4.2, unit: "pts", evidence_id: "ev-2" },
            { label: "Small cell", value: null, suppressed: true },
          ],
        },
      },
      {
        id: topic === "admissions" ? "funnel" : "trend",
        kind: "trend_vs_control",
        title: "Trend vs control",
        data: {
          value_label: "Current",
          control_label: "Control",
          points: [
            { label: "W1", value: 0.9, control_value: 0.94, evidence_id: "ev-3" },
            { label: "W2", value: 0.86, control_value: 0.94, evidence_id: "ev-4" },
          ],
        },
      },
    ],
    hypotheses: [
      {
        rank: 1,
        statement: `Likely synthetic ${topic} contributor`,
        evidence_grade: "B",
        confidence: "medium",
        rationale: "Synthetic rationale",
        evidence_ids: ["ev-1"],
      },
    ],
    findings: [{ id: "f1", text: `Synthetic finding for ${topic}`, evidence_ids: ["ev-1"] }],
    caveats: [`Synthetic caveat for ${topic}`],
    evidence_ledger: [
      {
        evidence_id: "ev-1",
        metric_id: "attendance_rate",
        metric_version: "1.0",
        query_id: "q-1",
        query_plan_hash: "hash-1",
        source_system: "synthetic_sis",
        source_scope: { section: "8B" },
        as_of: "2026-12-18T08:00:00+00:00",
        row_range_or_aggregate_hash: "row-hash-1",
        access_check: { allowed: true },
        calculation: "present / expected",
        value: 0.9,
        unit: "ratio",
        caveats: ["Synthetic evidence caveat"],
        citations: [{ source: "synthetic_sis", ref: "ref-1" }],
      },
    ],
    actions: [
      {
        action_id: "act-1",
        action_type: "SEND_PARENT_NOTIFICATION",
        action_class: "EXTERNAL_SEND",
        autonomy_level: "L3",
        title: "Draft parent note",
        destination: "family",
        owner_role: "attendance_officer",
        effort: "low",
        expected_effect: "Better follow-up",
        rationale: "Synthetic rationale",
        evidence_ids: ["ev-1"],
        recipients: ["syn-family-1"],
        payload: {},
      },
    ],
    follow_up: { metric_id: "attendance_rate", recheck_after_days: 14, status: "pending" },
  };
}

function recordFor(topic: string) {
  return {
    record_id: `rec-${topic}`,
    artifact_id: `art-${topic}`,
    schema_version: "1.0",
    topic,
    pattern: "root_cause_case_file",
    title: `Synthetic ${topic} investigation`,
    status: "ready",
    created_at: "2026-12-18T08:00:00+00:00",
    as_of: "2026-12-18T08:00:00+00:00",
    comparator: "control",
    artifact: artifactFor(topic),
    statistical_checks: [],
    replay_hash: `replay-${topic}`,
    record_version: 1,
    follow_up_subscription: {},
  };
}

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
    headers: { get: () => "application/json" },
  } as unknown as Response;
}

function textResponse(status: number, body: string, contentType: string): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => JSON.parse(body),
    text: async () => body,
    headers: { get: (name: string) => (name.toLowerCase() === "content-type" ? contentType : null) },
  } as unknown as Response;
}

describe("P5.12 Investigation Canvas surface", () => {
  it("renders the same generic artifact component for multiple synthetic topics", () => {
    for (const topic of ["attendance", "assessment", "clinic", "finance", "admissions"]) {
      const html = renderToStaticMarkup(
        createElement(InvestigationDetail, {
          record: recordFor(topic) as never,
          locale: "en",
          onSubscribe: () => {},
          onExport: () => {},
        }),
      );
      expect(html).toContain(`data-topic="${topic}"`);
      expect(html).toContain(`data-section="evidence_ledger"`);
      expect(html).toContain(`data-section="actions"`);
      expect(html).toContain("finding for " + topic);
      expect(html).toContain("caveat for " + topic);
      expect(html).toContain(`${topic} data caveat`);
      expect(html).toContain(`data-decomposition="kpi"`);
      expect(html).toContain(`data-decomposition="drivers"`);
      expect(html).toContain("Suppressed");
      expect(html).toContain("Likely " + topic + " contributor");
    }
  });

  it("renders citations, caveats, evidence grade, replay hash and read-only actions", () => {
    const html = renderToStaticMarkup(
      createElement(InvestigationDetail, {
        record: recordFor("attendance") as never,
        locale: "en",
        onSubscribe: () => {},
        onExport: () => {},
      }),
    );
    expect(html).toContain("replay-attendance");
    expect(html).toContain("Attendance Officer");
    expect(html).toContain("Stages through the Gate only");
    const actionsSection = html.slice(html.indexOf('data-section="actions"'));
    expect(actionsSection).toContain("Nothing happens without a person approving it");
    expect(actionsSection).not.toContain("<button");
    expect(html).toContain('data-action="export-json"');
    expect(html).toContain('data-action="export-html"');
    expect(html).toContain('data-action="subscribe"');
  });

  it("escapes untrusted content and never injects raw HTML", () => {
    const record = recordFor("attendance");
    record.artifact.title = "<script>alert('x')</script>";
    record.artifact.caveats = ["<img src=x onerror=alert(1)>"];
    const html = renderToStaticMarkup(
      createElement(InvestigationDetail, {
        record: record as never,
        locale: "en",
        onSubscribe: () => {},
        onExport: () => {},
      }),
    );
    expect(html).not.toContain("<script>alert");
    expect(html).not.toContain("<img src=x");
    expect(html).toContain("&lt;script&gt;");
  });

  it("shows honest loading, empty, flag-off and refusal states in plain EN/AR", () => {
    const loading = renderToStaticMarkup(
      createElement(InvestigateSurface, { actor, locale: "en" }),
    );
    expect(loading).toContain('data-state="loading"');
    expect(loading).toContain("Loading");

    const empty = renderToStaticMarkup(
      createElement(InvestigationList, {
        records: [],
        locale: "en",
        onOpen: () => {},
        onCreate: () => {},
        loading: false,
      }),
    );
    expect(empty).toContain("No investigations");

    const refusal = renderToStaticMarkup(
      createElement(InvestigationRefusal, {
        code: "NO_EVIDENCE",
        missing: ["verified evidence"],
        nextSteps: ["Adjust the scope and try again"],
        locale: "ar",
      }),
    );
    expect(refusal).toContain('dir="rtl"');
    expect(refusal).toContain('data-refusal-code="NO_EVIDENCE"');
    expect(refusal).not.toContain(">NO_EVIDENCE<");
    expect(refusal).toContain("الأدلة");

    const ar = renderToStaticMarkup(
      createElement(InvestigationList, {
        records: [recordFor("attendance") as never],
        locale: "ar",
        onOpen: () => {},
        onCreate: () => {},
        loading: false,
      }),
    );
    expect(ar).toContain('lang="ar"');
    expect(ar).toContain('dir="rtl"');
  });

  it("maps API errors to plain language without exposing bare machine codes", () => {
    const apiError = new InvestigateApiError("POLICY_MCP_UNAVAILABLE", 422, false);
    expect(apiError.userMessage("en")).not.toBe("POLICY_MCP_UNAVAILABLE");
    expect(apiError.userMessage("en").length).toBeGreaterThan(20);
    expect(apiError.userMessage("ar")).not.toContain("POLICY_MCP_UNAVAILABLE");
    const disabled = new InvestigateApiError("FEATURE_DISABLED", 403, false);
    expect(disabled.userMessage("en").toLowerCase()).toContain("not enabled");
  });

  it("creates, lists, subscribes and exports with CSRF and injected fetch", async () => {
    const calls: Array<{ url: string; method: string; headers: Record<string, string>; body?: string }> = [];
    const record = recordFor("attendance");
    const fetchImpl = async (input: string, init?: RequestInit): Promise<Response> => {
      const headers: Record<string, string> = {};
      const raw = init?.headers;
      if (raw && typeof raw === "object" && !Array.isArray(raw)) {
        for (const [key, value] of Object.entries(raw)) {
          if (typeof value === "string") headers[key] = value;
        }
      }
      calls.push({
        url: input,
        method: init?.method ?? "GET",
        headers,
        ...(typeof init?.body === "string" ? { body: init.body } : {}),
      });
      if (input.endsWith("/investigations") && init?.method === "POST") {
        return jsonResponse(201, record);
      }
      if (input.endsWith("/investigations")) {
        return jsonResponse(200, { investigations: [record], count: 1 });
      }
      if (input.includes("/subscribe")) {
        return jsonResponse(200, { ...record, follow_up_subscription: { status: "active" } });
      }
      if (input.includes("/export")) {
        return textResponse(200, "{\"ok\":true}", "application/json");
      }
      return jsonResponse(404, { detail: "missing" });
    };

    const api = createInvestigationApi({
      fetchImpl,
      baseUrl: "/api/enterprise/v1",
      readCsrf: () => "syn-csrf-token",
    });
    const listed = await api.listInvestigations();
    expect(listed).toHaveLength(1);
    expect(listed[0].record_id).toBe("rec-attendance");
    expect(calls[0].method).toBe("GET");
    expect(calls[0].headers["X-CSRF-Token"]).toBeUndefined();

    const created = await api.createInvestigation({
      topic: "attendance",
      pattern: "root_cause_case_file",
      scope: { grade: "8" },
    });
    expect(created.record_id).toBe("rec-attendance");
    expect(calls[1].method).toBe("POST");
    expect(calls[1].headers["X-CSRF-Token"]).toBe("syn-csrf-token");
    expect(JSON.parse(calls[1].body ?? "{}").topic).toBe("attendance");

    const subscribed = await api.subscribeInvestigation("rec-attendance", 14);
    expect(subscribed.follow_up_subscription?.["status"]).toBe("active");
    expect(calls[2].url).toContain("/investigations/rec-attendance/subscribe");
    expect(calls[2].headers["X-CSRF-Token"]).toBe("syn-csrf-token");

    const exported = await api.exportInvestigation("rec-attendance", "json");
    expect(exported.contentType).toContain("application/json");
    expect(exported.text).toContain("\"ok\":true");
    expect(calls[3].url).toContain("format=json");
    expect(calls[3].headers["X-CSRF-Token"]).toBeUndefined();
  });

  it("loads investigation scope options and renders the scoped starter form", async () => {
    const optionsPayload = {
      supported: true,
      topics: [
        { id: "attendance", required: ["grade"], optional: ["section_id"], available: true },
        {
          id: "assessment",
          required: ["grade", "subject"],
          optional: ["section_id"],
          available: true,
        },
        { id: "clinic", required: [], optional: ["grade"], available: true },
        { id: "finance", required: [], optional: ["grade"], available: true },
        {
          id: "admissions",
          required: [],
          optional: [],
          available: false,
          note: "Admissions funnel data is not connected yet.",
        },
      ],
      grades: ["8", "9"],
      subjects_by_grade: { "8": ["Mathematics", "Science"], "9": ["Mathematics"] },
      sections_by_grade: {
        "8": [{ section_id: "sec-8a", label: "8A" }],
        "9": [{ section_id: "sec-9a", label: "9A" }],
      },
    };
    const calls: string[] = [];
    const api = createInvestigationApi({
      baseUrl: "/api/enterprise/v1",
      readCsrf: () => "syn-csrf",
      fetchImpl: async (input) => {
        calls.push(input);
        return jsonResponse(200, optionsPayload);
      },
    });
    const loaded = await api.getInvestigationOptions();
    expect(calls[0]).toContain("/investigations/options");
    expect(loaded.grades).toEqual(["8", "9"]);
    expect(loaded.subjects_by_grade["8"]).toContain("Mathematics");
    expect(loaded.sections_by_grade["8"][0].section_id).toBe("sec-8a");

    const html = renderToStaticMarkup(
      createElement(InvestigationList, {
        records: [],
        locale: "en",
        onOpen: () => {},
        onCreate: () => {},
        loading: false,
        options: loaded,
      }),
    );
    expect(html).toContain('name="grade"');
    expect(html).toContain('value="8"');
    expect(html).toContain("Assessment");
    expect(html).toContain("Admissions");
    expect(html).toContain("Admissions funnel data is not connected yet.");
    expect(html).toContain("Start investigation");

    const detailHtml = renderToStaticMarkup(
      createElement(InvestigationDetail, {
        record: recordFor("attendance") as never,
        locale: "en",
        onSubscribe: () => {},
        onExport: () => {},
        onBack: () => {},
      }),
    );
    expect(detailHtml).toContain('data-action="back"');
    expect(detailHtml).toContain("Back to investigations");
  });

  it("turns refusal responses into plain errors with missing/next steps", async () => {
    const fetchImpl = async (): Promise<Response> =>
      jsonResponse(422, {
        status: "refused",
        code: "NO_EVIDENCE",
        message: "I can't build this investigation because the evidence is not available yet.",
        missing: ["verified evidence"],
        next_steps: ["Adjust the scope and try again"],
        request_id: "req-syn-1",
      });
    const api = createInvestigationApi({
      fetchImpl,
      baseUrl: "/api/enterprise/v1",
      readCsrf: () => "syn-csrf",
    });
    await expect(
      api.createInvestigation({ topic: "attendance", scope: {} }),
    ).rejects.toMatchObject({
      code: "NO_EVIDENCE",
      status: 422,
      refusal: true,
      missing: ["verified evidence"],
      nextSteps: ["Adjust the scope and try again"],
    });
  });

  it("loads the AI investigation catalog and runs free-form questions with scope", async () => {
    const calls: Array<{
      url: string;
      method: string;
      headers: Record<string, string>;
      body?: string;
    }> = [];
    const catalogPayload = {
      supported: true,
      ai_enabled: true,
      skills_enabled: true,
      policy_available: true,
      grades: ["8", "9"],
      sections_by_grade: { "8": ["8A", "8B"], "9": ["9A"] },
      subjects_by_grade: { "8": ["Mathematics"], "9": [] },
      assessments: [
        { grade: "8", subject: "Mathematics", unit: "Unit 1", name: "Quiz", published: true },
      ],
      max_week: 6,
      topics: [
        {
          id: "attendance",
          label: "Attendance",
          description: "Why attendance changed",
          required: ["grade"],
        },
      ],
      metrics: [],
      examples: ["Which grades have overdue fees?", "Why did attendance change in Grade 8?"],
      capabilities: [
        {
          id: "school_records",
          label: "School records",
          description: "Verified counts and totals",
          mode: "records",
          available: true,
          domains: ["finance", "attendance"],
        },
      ],
    };
    const answerPayload = {
      status: "artifact",
      question: "Which grades have overdue fees?",
      message: "Outstanding fees were checked.",
      interpretation: "Grade 8 has overdue fees.",
      steps: ["Computed finance aggregates"],
      results: [
        {
          kind: "school_records",
          topic: "finance",
          scope_summary: "Finance · Grade 8",
          data: { status: "ok", facts: { overdue_count: 2 } },
        },
      ],
      follow_ups: ["Show overdue fees by status"],
      planner: { provider: "openrouter", used_model: "synthetic/free:free", tool_names: ["query_school_records"] },
    };
    const fetchImpl = async (input: string, init?: RequestInit): Promise<Response> => {
      const headers: Record<string, string> = {};
      const raw = init?.headers;
      if (raw && typeof raw === "object" && !Array.isArray(raw)) {
        for (const [key, value] of Object.entries(raw)) {
          if (typeof value === "string") headers[key] = value;
        }
      }
      calls.push({
        url: input,
        method: init?.method ?? "GET",
        headers,
        ...(typeof init?.body === "string" ? { body: init.body } : {}),
      });
      if (input.endsWith("/investigations/ai/catalog")) return jsonResponse(200, catalogPayload);
      if (input.endsWith("/investigations/ai/run")) return jsonResponse(200, answerPayload);
      return jsonResponse(404, { detail: "missing" });
    };
    const api = createInvestigationApi({
      fetchImpl,
      baseUrl: "/api/enterprise/v1",
      readCsrf: () => "syn-csrf-ai",
    });
    const catalog = await api.getInvestigationCatalog();
    expect(catalog.supported).toBe(true);
    expect(catalog.ai_enabled).toBe(true);
    expect(catalog.skills_enabled).toBe(true);
    expect(catalog.sections_by_grade["8"]).toEqual(["8A", "8B"]);
    expect(catalog.examples).toContain("Which grades have overdue fees?");
    expect(catalog.capabilities[0].domains).toEqual(["finance", "attendance"]);
    expect(calls[0].url).toBe("/api/enterprise/v1/investigations/ai/catalog");
    expect(calls[0].headers["X-CSRF-Token"]).toBeUndefined();

    const answer = await api.runAiInvestigation("Which grades have overdue fees?", { grade: "8" });
    expect(answer.status).toBe("artifact");
    expect(answer.results?.[0].kind).toBe("school_records");
    expect(answer.planner?.tool_names).toEqual(["query_school_records"]);
    expect(calls[1].method).toBe("POST");
    expect(calls[1].headers["X-CSRF-Token"]).toBe("syn-csrf-ai");
    expect(JSON.parse(calls[1].body ?? "{}")).toEqual({
      question: "Which grades have overdue fees?",
      overrides: { grade: "8" },
    });
  });

  it("renders AI school-record and policy results in plain language", () => {
    const records = renderToStaticMarkup(
      createElement(RecordsResultCard, {
        locale: "en",
        item: {
          kind: "school_records",
          topic: "finance",
          scope_summary: "Finance · Grade 8",
          data: {
            status: "ok",
            source: "connected_school_records",
            as_of: "2026-12-18T08:00:00+00:00",
            facts: {
              overdue_count: 3,
              overdue_aed: 1500,
              by_status: { paid: { count: 2, amount_aed: 500 } },
              caveat: "Invoices due before the as-of date count as overdue.",
            },
          },
        },
      }),
    );
    expect(records).toContain("Finance · Grade 8");
    expect(records).toContain("Overdue invoices");
    expect(records).toContain("Overdue amount (AED)");
    expect(records).toContain("1,500");
    expect(records).toContain("By status");
    expect(records).toContain("Amount (AED)");
    expect(records).toContain("connected_school_records");
    expect(records).not.toContain("overdue_count");
    expect(records).not.toContain("amount_aed");

    const policy = renderToStaticMarkup(
      createElement(PolicyResultCard, {
        locale: "en",
        item: {
          kind: "policy",
          topic: "moe.child_protection",
          scope_summary: "Synthetic Child Protection Policy · C1",
          data: {
            status: "ok",
            title: "Synthetic Child Protection Policy",
            source: "UAE Ministry of Education",
            revision: "2.0",
            effective_date: "2025-09-01",
            clause_id: "C1",
            heading: "Safeguarding lead",
            text: "Schools must have a designated safeguarding lead.",
            caveat: "Confirm with the official source before acting.",
            citation: {
              source: "UAE Ministry of Education",
              revision: "2.0",
              effective_date: "2025-09-01",
              clause_id: "C1",
            },
          },
        },
      }),
    );
    expect(policy).toContain("Official policy");
    expect(policy).toContain("Child Protection Policy");
    expect(policy).toContain("UAE Ministry of Education");
    expect(policy).toContain("Revision: 2.0");
    expect(policy).toContain("Effective: 2025-09-01");
    expect(policy).toContain("Clause: C1");
    expect(policy).toContain("Safeguarding lead");
    expect(policy).toContain("Schools must have a designated safeguarding lead.");
    expect(policy).toContain("Confirm with the official source before acting.");
    expect(policy).not.toContain("effective_date");
  });

  it("renders the production AI investigation shell in EN and AR", () => {
    const api = createInvestigationApi({
      fetchImpl: async () => jsonResponse(200, {}),
    });
    const en = renderToStaticMarkup(
      createElement(AiInvestigationSection, { api, locale: "en" }),
    );
    expect(en).toContain("Ask anything about your school");
    expect(en).toContain("alan-investigate-ai-question");
    expect(en).toContain("Refine the scope");
    expect(en).toContain("/skills");
    expect(en).toContain("Investigate");

    const ar = renderToStaticMarkup(
      createElement(AiInvestigationSection, { api, locale: "ar" }),
    );
    expect(ar).toContain('dir="rtl"');
    expect(ar).toContain("اسأل عن أي شيء في مدرستك");
  });
});
