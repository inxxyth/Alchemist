import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { makeFetch } from "../../testSupport";
import {
  GraphMemoryApiError,
  GraphMemorySurface,
  GraphMemoryView,
  createGraphMemoryApi,
  graphMemoryErrorText,
  type GraphMemoryViewState,
} from "./GraphMemorySurface";

function baseState(overrides: Partial<GraphMemoryViewState> = {}): GraphMemoryViewState {
  return {
    tab: "graph",
    loading: false,
    busy: false,
    error: null,
    graph: {
      status: "ok",
      as_of: "2026-12-18",
      filtered_count: 2,
      nodes: [
        {
          node_id: "node-1",
          node_type: "Standard",
          label: "Attendance standard",
          domain: "attendance",
          source_ref: "policy:moe-attendance-2026",
          valid_from: "2026-09-01",
          valid_to: "2027-06-30",
        },
      ],
      edges: [
        {
          edge_id: "edge-1",
          edge_type: "IMPLEMENTS",
          source: "node-1",
          target: "node-2",
          source_ref: "policy:moe-attendance-2026",
        },
      ],
      source_links: ["policy:moe-attendance-2026"],
    },
    memorySummary: {
      status: "ok",
      as_of: "2026-12-18T08:00:00Z",
      total_accessible_entries: 3,
      stores: [
        {
          store: "staff_profile",
          description: "Private staff preferences.",
          accessible_entry_count: 2,
          staff_profile_self_only: true,
        },
        {
          store: "organizational",
          description: "School operating knowledge.",
          accessible_entry_count: 1,
        },
      ],
    },
    searchResult: null,
    forgetReceipt: null,
    notice: null,
    ...overrides,
  };
}

function renderView(overrides: Partial<GraphMemoryViewState> = {}, locale: "en" | "ar" = "en") {
  return renderToStaticMarkup(
    createElement(GraphMemoryView, {
      state: baseState(overrides),
      locale,
      onTab: () => undefined,
      onRefresh: () => undefined,
      onGraphQuery: () => undefined,
      onMemorySearch: () => undefined,
      onForget: () => undefined,
    }),
  );
}

function visible(html: string): string {
  return html.replace(/<[^>]*>/g, " ");
}

describe("GraphMemorySurface", () => {
  it("renders graph nodes, edges, sources and validity windows", () => {
    const html = renderView();
    expect(html).toContain("Attendance standard");
    expect(html).toContain("policy:moe-attendance-2026");
    expect(html).toContain("2026-09-01");
    expect(html).toContain("2027-06-30");
    expect(html).toContain("IMPLEMENTS");
    expect(html).toContain("Source links");
    expect(visible(html)).toContain("hidden by role, tenant or date filters");
  });

  it("renders honest empty graph state and message", () => {
    const html = renderView({
      graph: { nodes: [], edges: [], source_links: [], empty: true, message: "No graph records your role can access match this view." },
    });
    expect(visible(html)).toContain("No graph records your role can access match this view.");
  });

  it("renders all five memory stores, self-only marker and search entries with provenance", () => {
    const html = renderView({
      tab: "memory",
      searchResult: {
        status: "ok",
        searched_count: 4,
        acl_filtered_count: 1,
        entries: [
          {
            memory_id: "mem-1",
            store: "organizational",
            content: "Attendance escalation uses the three-day ladder.",
            confidence: 0.9,
            provenance: { source_ref: "policy:attendance" },
            effective_from: "2026-09-01",
            effective_to: "2027-06-30",
            conflict: true,
          },
        ],
      },
    });
    expect(html).toContain("staff_profile");
    expect(html).toContain("organizational");
    expect(html).toContain("Visible only to the staff member who owns it");
    expect(html).toContain("Attendance escalation uses the three-day ladder.");
    expect(html).toContain("policy:attendance");
    expect(html).toContain("Conflict flagged");
    expect(html).toContain("hidden by permission");
    expect(visible(html)).toContain("Student facts are never stored in memory.");
  });

  it("renders empty memory search refusal in plain language", () => {
    const html = renderView({
      tab: "memory",
      searchResult: {
        status: "empty",
        entries: [],
        message: "No memories your role can access matched that search.",
        refusal: { code: "NO_EVIDENCE" },
      },
    });
    expect(visible(html)).toContain("No memories your role can access matched that search.");
    expect(html).not.toContain("NO_EVIDENCE");
  });

  it("renders staged forget receipt with dual approval and no immediate deletion", () => {
    const html = renderView({
      tab: "forget",
      forgetReceipt: {
        status: "pending_approval",
        subject_ref: "staff:syn-staff-001",
        deleted: false,
        approval_id: "approval-123",
        approval_status: "PENDING_HUMAN_APPROVAL",
        requires_dual_approval: true,
        message: "The memory erasure request has been staged for two named human approvers.",
      },
      notice: "The memory erasure request has been staged for two named human approvers.",
    });
    expect(visible(html)).toContain("Erasure request staged");
    expect(html).toContain("approval-123");
    expect(html).toContain("PENDING_HUMAN_APPROVAL");
    expect(visible(html)).toContain("Requires two named approvers");
    expect(visible(html).replace(/\s+/g, " ")).toContain("Deleted immediately no");
    expect(visible(html)).toContain("Nothing is deleted immediately");
    expect(visible(html).toLowerCase()).toContain("student references are refused");
  });

  it("renders ACL denial as a plain-language state, never a bare code", () => {
    const error = new GraphMemoryApiError("ACL_DENIED", 403, true);
    const html = renderView({ error });
    expect(html).toContain('data-acl-denied="true"');
    expect(visible(html)).toContain("Your role cannot view this");
    expect(visible(html)).not.toContain("ACL_DENIED");
    expect(graphMemoryErrorText(error, "ar")).toContain("دورك لا يسمح");
    expect(graphMemoryErrorText(new GraphMemoryApiError("GATE_BLOCKED", 422, true), "en")).toContain(
      "nothing was deleted",
    );
  });

  it("renders Arabic right-to-left copy", () => {
    const html = renderView({}, "ar");
    expect(html).toContain('lang="ar"');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain("ما يعرفه آلان");
    expect(html).toContain("مستكشف الرسم");
  });

  it("shows initial loading state on the live surface", () => {
    const { fetchImpl } = makeFetch(() => ({ status: 200, body: { nodes: [], edges: [] } }));
    const html = renderToStaticMarkup(
      createElement(GraphMemorySurface, {
        actor: {
          actorId: "syn-actor-gm",
          actorType: "staff",
          schoolId: "syn-school-1",
          roles: ["principal"],
          scopes: ["school:syn-school-1"],
        },
        locale: "en",
        fetchImpl,
      }),
    );
    expect(visible(html)).toContain("Loading school graph and memory");
  });

  it("calls graph/memory endpoints with CSRF on mutations", async () => {
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.url.includes("/graph/query")) {
        return { status: 200, body: { nodes: [], edges: [], source_links: [] } };
      }
      if (req.url.endsWith("/memory/summary")) {
        return { status: 200, body: { stores: [], total_accessible_entries: 0 } };
      }
      if (req.url.endsWith("/memory/search")) {
        return { status: 200, body: { entries: [], searched_count: 0 } };
      }
      if (req.url.endsWith("/memory/forget")) {
        return {
          status: 200,
          body: {
            status: "pending_approval",
            deleted: false,
            approval_id: "ap-1",
            requires_dual_approval: true,
          },
        };
      }
      return { status: 404, body: { code: "NOT_FOUND" } };
    });
    const api = createGraphMemoryApi({ fetchImpl, readCsrf: () => "csrf-gm" });
    await api.queryGraph({ node_type: "Standard", domain: "attendance", as_of: "2026-12-18" });
    await api.memorySummary();
    await api.searchMemory("attendance");
    const receipt = await api.forgetMemory("staff:syn-staff-001", "request");
    expect(receipt.approval_id).toBe("ap-1");
    expect(calls[0].url).toContain("node_type=Standard");
    expect(calls[0].url).toContain("as_of=2026-12-18");
    const posts = calls.filter((call) => call.method === "POST");
    expect(posts.length).toBe(2);
    for (const call of posts) {
      expect(call.headers["X-CSRF-Token"]).toBe("csrf-gm");
      expect(call.credentials).toBe("include");
    }
    expect(JSON.parse(posts[1].body ?? "{}")).toMatchObject({
      subject_ref: "staff:syn-staff-001",
      reason: "request",
    });
  });
});
