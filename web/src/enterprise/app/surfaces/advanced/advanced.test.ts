import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { makeFetch } from "../../testSupport";
import {
  AdvancedApiError,
  AdvancedSurface,
  AdvancedView,
  advancedErrorText,
  createAdvancedApi,
  type AdvancedState,
} from "./AdvancedSurface";

function baseState(overrides: Partial<AdvancedState> = {}): AdvancedState {
  return {
    tab: "analytics",
    loading: false,
    busy: false,
    error: null,
    result: null,
    earlyWarning: {
      advisory_only: true,
      human_review_required: true,
      automated_decision_allowed: false,
      review_decisions: ["accept_advisory", "request_more_evidence"],
    },
    queue: { documents: [], rejected_uploads: [], pending_review_count: 0, direct_writes: false },
    documentResult: null,
    conversations: null,
    inboxMessage: null,
    regions: null,
    dialects: null,
    regulators: null,
    residency: null,
    localStatus: null,
    ...overrides,
  };
}

function renderView(overrides: Partial<AdvancedState> = {}, locale: "en" | "ar" = "en") {
  return renderToStaticMarkup(
    createElement(AdvancedView, {
      state: baseState(overrides),
      locale,
      onTab: () => undefined,
      onRefresh: () => undefined,
      onForecast: () => undefined,
      onFairness: () => undefined,
      onMockInspection: () => undefined,
      onBriefing: () => undefined,
      onUploadDocument: () => undefined,
      onStageReply: () => undefined,
      onEvaluate: () => undefined,
    }),
  );
}

function visible(html: string): string {
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

describe("AdvancedSurface", () => {
  it("renders analytics as advisory-only with review decisions and forms", () => {
    const html = renderView();
    expect(visible(html)).toContain("Advisory only");
    expect(visible(html)).toContain("No automated action is taken");
    expect(visible(html)).toContain("accept_advisory");
    expect(visible(html)).toContain("Forecast");
    expect(visible(html)).toContain("Fairness review");
    expect(visible(html)).toContain("Mock inspection question");
    const result = renderView({ result: { status: "ok", caveat: "Advisory forecast" } });
    expect(result).toContain("Advisory forecast");
  });

  it("renders ingestion queue and side-by-side document verification", () => {
    const html = renderView({
      tab: "ingestion",
      queue: {
        documents: [{ document_id: "doc-1", status: "awaiting_human_verification" }],
        rejected_uploads: [{ document_id: "doc-bad", status: "quarantined_rejected" }],
        pending_review_count: 1,
      },
      documentResult: {
        document_id: "doc-1",
        status: "awaiting_human_verification",
        extracted: { Student: "SYN-001", Section: "8A" },
        next_step: "A different named reviewer must verify the extracted fields.",
      },
      result: { status: "refused", refusal: { code: "UNTRUSTED_INSTRUCTION" }, deterministic_offline: true },
    });
    expect(visible(html)).toContain("Build an offline voice briefing");
    expect(visible(html)).toContain("Document review result");
    expect(visible(html)).toContain("Extracted fields (side by side with verification)");
    expect(visible(html)).toContain("SYN-001");
    expect(visible(html)).toContain("Pending human review: 1");
    expect(visible(html)).toContain("quarantined_rejected");
    expect(visible(html)).toContain("UNTRUSTED_INSTRUCTION");
  });

  it("renders parent inbox conversations and staged reply notice", () => {
    const html = renderView({
      tab: "inbox",
      conversations: [
        {
          conversation_id: "conv-1",
          family_id: "syn-family-1",
          channel: "email",
          reply_count: 1,
          urgent: true,
          replies: [{ reply_id: "r-1", text: "Synthetic parent question" }],
        },
      ],
      inboxMessage: "The reply was staged for named human approval. Nothing has been sent.",
    });
    expect(visible(html)).toContain("syn-family-1");
    expect(visible(html)).toContain("Synthetic parent question");
    expect(visible(html)).toContain("urgent");
    expect(visible(html)).toContain("Stage reply for approval");
    expect(visible(html)).toContain("Nothing has been sent.");
    expect(visible(html)).toContain("never sent directly");
  });

  it("renders GCC profiles and honest not-provisioned regulators and residency", () => {
    const html = renderView({
      tab: "gcc",
      regions: {
        regions: [
          {
            country_code: "AE",
            timezone: "Asia/Dubai",
            locale: "ar-AE",
            curfew_start: "20:00",
            curfew_end: "07:00",
            residency_region: "uae",
          },
        ],
      },
      dialects: { supported_dialects: ["gulf", "levantine"], profiles: [] },
      regulators: {
        status: "not-provisioned",
        regulators: [
          {
            regulator_id: "moe-ae",
            status: "not-provisioned",
            provisioned: false,
            detail: "No regulator connector is registered in this deployment.",
          },
        ],
      },
      residency: { status: "not-provisioned", countries: [{ country_code: "AE", provisioned: false }] },
    });
    expect(visible(html)).toContain("AE");
    expect(visible(html)).toContain("moe-ae");
    expect(visible(html)).toContain("not-provisioned");
    expect(visible(html)).toContain("No regulator connector is registered");
    expect(visible(html)).toContain("remain not provisioned until external gates");
    expect(visible(html)).toContain("gulf");
  });

  it("renders local inference as not provisioned and keeps synthetic offline evaluation", () => {
    const html = renderView({
      tab: "local-inference",
      localStatus: {
        status: "not-provisioned",
        provisioned: false,
        local_node: "not-provisioned",
        offline_mode: "on",
        network_calls_made: false,
      },
      result: { provisioned: false, offline: true, live_network_called: false, note: "Synthetic offline route comparison only" },
    });
    expect(visible(html)).toContain("Local GPU inference is not provisioned in this deployment");
    expect(html).toContain('data-provisioned="false"');
    expect(visible(html)).toContain("offline_mode: on");
    expect(visible(html)).toContain("Synthetic offline route comparison only");
    expect(visible(html)).toContain("Run offline evaluation");
  });

  it("renders plain-language refusals and Arabic right-to-left copy", () => {
    const untrusted = new AdvancedApiError("UNTRUSTED_INSTRUCTION", 422, true);
    const html = renderView({ tab: "inbox", error: untrusted });
    expect(html).toContain('data-refusal-code="UNTRUSTED_INSTRUCTION"');
    expect(visible(html)).toContain("Quarantine it and ask a named staff member to review it.");
    expect(visible(html)).not.toContain("UNTRUSTED_INSTRUCTION");
    expect(advancedErrorText(new AdvancedApiError("POLICY_MCP_UNAVAILABLE", 422, true), "ar")).toContain(
      "مصدر سياسة",
    );
    const ar = renderView({}, "ar");
    expect(ar).toContain('lang="ar"');
    expect(ar).toContain('dir="rtl"');
    expect(ar).toContain("العروض المتقدمة");
    expect(ar).toContain("استشاري فقط");
  });

  it("shows initial loading state on the live surface", () => {
    const { fetchImpl } = makeFetch(() => ({ status: 200, body: {} }));
    const html = renderToStaticMarkup(
      createElement(AdvancedSurface, {
        actor: {
          actorId: "syn-actor-advanced",
          actorType: "staff",
          schoolId: "syn-school-1",
          roles: ["principal"],
          scopes: ["school:syn-school-1"],
        },
        locale: "en",
        fetchImpl,
      }),
    );
    expect(visible(html)).toContain("Loading advanced view");
  });

  it("calls advanced endpoints with CSRF and parses responses", async () => {
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.url.endsWith("/analytics/early-warning")) {
        return { status: 200, body: { advisory_only: true, review_decisions: [] } };
      }
      if (req.method === "POST") {
        return { status: 200, body: { status: "ok", echo: true } };
      }
      return { status: 200, body: {} };
    });
    const api = createAdvancedApi({ fetchImpl, readCsrf: () => "csrf-adv" });
    await api.get("/analytics/early-warning");
    await api.post("/analytics/forecast", { metric: "attendance_rate", values: [0.9], horizon: 2 });
    await api.post("/comms/inbound/conv-1/reply", {
      content: "Draft reply",
      template_id: "attendance_followup_v1",
    });
    await api.post("/local-inference/evaluate", { samples: [] });
    expect(calls.length).toBe(4);
    const posts = calls.filter((call) => call.method === "POST");
    expect(posts.length).toBe(3);
    for (const call of posts) {
      expect(call.headers["X-CSRF-Token"]).toBe("csrf-adv");
      expect(call.credentials).toBe("include");
    }
    expect(posts[0].url).toContain("/analytics/forecast");
    expect(JSON.parse(posts[1].body ?? "{}")).toMatchObject({
      content: "Draft reply",
      template_id: "attendance_followup_v1",
    });
    expect(posts[1].url).toContain("/comms/inbound/conv-1/reply");
  });
});
