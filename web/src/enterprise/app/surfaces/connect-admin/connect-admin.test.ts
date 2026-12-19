import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { makeFetch } from "../../testSupport";
import {
  ConnectAdminApiError,
  ConnectAdminSurface,
  ConnectAdminView,
  connectAdminErrorText,
  createConnectAdminApi,
  type ConnectAdminState,
} from "./ConnectAdminSurface";

function baseState(overrides: Partial<ConnectAdminState> = {}): ConnectAdminState {
  return {
    tab: "access",
    loading: false,
    busy: false,
    error: null,
    sectionNote: null,
    accessMatrix: {
      roles: ["principal", "it_admin", "dpo"],
      domains: { attendance: "D1", clinic: "D3" },
      evaluated_for_actor: { attendance: true, clinic: false },
    },
    standingRules: { rules: [{ rule_id: "r1", action: "send_reminder", ceiling: "L1" }] },
    audit: {
      audit: { chain_verified: true, event_count: 4, recent: [{ event_type: "admin.viewed" }] },
      break_glass_log: [],
    },
    outbox: [],
    usage: {
      billing: { plan: "synthetic-pilot", monthly_budget_usd: 250, current_spend_usd: 10 },
      tenant_limits: { monthly_budget_usd: 250, rate_limit_per_minute: 60 },
      feature_flags: { "enterprise.today.v1": true },
      kill_switch: { engaged: false, reason: null },
    },
    retention: [],
    schools: [{ school_id: "syn-school-alpha", name: "Synthetic Alpha" }],
    benchmarks: null,
    compliance: {
      certification_status: "not_certified",
      security_findings: { open: 0 },
      dpia: { status: "template" },
    },
    drills: [],
    connectors: null,
    staged: null,
    ...overrides,
  };
}

function renderView(overrides: Partial<ConnectAdminState> = {}, locale: "en" | "ar" = "en") {
  return renderToStaticMarkup(
    createElement(ConnectAdminView, {
      state: baseState(overrides),
      locale,
      onTab: () => undefined,
      onRefresh: () => undefined,
      onRetention: () => undefined,
      onFeatureFlag: () => undefined,
      onKillSwitch: () => undefined,
    }),
  );
}

function visible(html: string): string {
  return html.replace(/<[^>]*>/g, " ");
}

describe("ConnectAdminSurface", () => {
  it("renders access matrix, domains and standing rules", () => {
    const html = renderView();
    expect(html).toContain("Access matrix and standing rules");
    expect(html).toContain("principal");
    expect(html).toContain("attendance");
    expect(html).toContain("Allowed");
    expect(html).toContain("Not allowed");
    expect(html).toContain("send_reminder");
  });

  it("renders audit, break-glass and empty outbox honestly", () => {
    const html = renderView({ tab: "audit" });
    expect(html).toContain("Audit chain verified");
    expect(html).toContain("true");
    expect(html).toContain("Recorded events");
    expect(visible(html)).toContain("No outbound deliveries have been staged yet.");
  });

  it("renders usage, retention and Gate-staged admin mutations with dual control", () => {
    const html = renderView({
      tab: "usage",
      staged: {
        status: "staged",
        dual_control_required: true,
        requires_second_approver: true,
        applied: false,
        message: "The admin change was staged for two distinct approvers. Nothing has been applied yet.",
        approval: { id: "approval-admin-1", status: "PENDING_HUMAN_APPROVAL" },
      },
    });
    expect(visible(html)).toContain("Change staged for approval");
    expect(visible(html)).toContain("Nothing has been applied yet");
    expect(html).toContain("approval-admin-1");
    expect(html).toContain("PENDING_HUMAN_APPROVAL");
    expect(html).toContain("Stage flag change");
    expect(html).toContain("Stage kill switch");
    expect(html).toContain("Stage retention change");
    expect(visible(html)).toContain("Secrets are never shown here");
  });

  it("renders group schools and suppresses small benchmark cells", () => {
    const html = renderView({
      tab: "group",
      benchmarks: {
        threshold: 5,
        school_count: 3,
        aggregate_only: true,
        no_reidentification: true,
        metrics: {
          attendance_rate: {
            cells: [
              { school_id: "syn-school-alpha", value: 9, suppressed: false },
              { school_id: "syn-school-beta", value: null, suppressed: true },
            ],
            group_total: null,
            suppressed_cells: 1,
          },
        },
      },
    });
    expect(html).toContain("Synthetic Alpha");
    expect(html).toContain("syn-school-alpha");
    expect(visible(html)).toContain("Suppressed (small cell)");
    expect(html).toContain('data-suppressed="true"');
    expect(visible(html)).toContain("No re-identification");
  });

  it("renders compliance pack honestly as not certified and shows recorded drills", () => {
    const html = renderView({
      tab: "compliance",
      drills: [{ drill_id: "drill-1", status: "recorded" }],
    });
    expect(html).toContain("not_certified");
    expect(html).toContain("drill-1");
    expect(visible(html)).toContain("Only recorded drills are shown");
  });

  it("renders connectors as an honest not-connected state with outbox health", () => {
    const html = renderView({ tab: "connectors" });
    expect(html).toContain('data-connectors-provisioned="false"');
    expect(visible(html)).toContain("not connected in this deployment yet");
    expect(visible(html)).toContain("nothing here is simulated");
    expect(visible(html)).toContain("No outbound deliveries have been staged yet.");
  });

  it("renders configured connectors, verified activity, handlers and worker status", () => {
    const html = renderView({
      tab: "connectors",
      connectors: {
        connectors: [
          {
            connector_id: "gmail",
            display_name: "Gmail (approved email)",
            status: "configured",
            verified: true,
            note: "Google credentials are configured.",
            execution_path: "Gate approval then outbox delivery",
          },
          {
            connector_id: "policy_mcp",
            display_name: "Policy MCP",
            status: "not_configured",
            verified: false,
            note: "No Policy MCP endpoint is configured in this deployment.",
            execution_path: "Read-only policy document lookup",
          },
        ],
        outbox_handlers: ["parent_circular", "classroom_post"],
        event_worker: { running: true, event_count: 3, sources: ["gmail"] },
      },
    });
    expect(html).toContain('data-connectors-provisioned="true"');
    expect(html).toContain('data-connector-id="gmail"');
    expect(html).toContain('data-connector-status="configured"');
    expect(html).toContain('data-connector-id="policy_mcp"');
    expect(html).toContain('data-connector-status="not_configured"');
    expect(html).toContain('data-connector-verified="true"');
    expect(visible(html)).toContain("Configured");
    expect(visible(html)).toContain("Not configured");
    expect(visible(html)).toContain("parent_circular");
    expect(visible(html)).toContain("classroom_post");
    expect(visible(html)).toContain("Running");
    expect(visible(html)).toContain("Events observed: 3");
  });

  it("renders refusals in plain language and Arabic RTL copy", () => {
    const error = new ConnectAdminApiError("FORBIDDEN", 403, true);
    const html = renderView({ error });
    expect(html).toContain('data-refusal-code="FORBIDDEN"');
    expect(visible(html)).toContain("does not allow viewing or changing this admin section");
    expect(visible(html)).not.toContain("FORBIDDEN");
    expect(connectAdminErrorText(error, "ar")).toContain("دورك لا يسمح");
    const ar = renderView({}, "ar");
    expect(ar).toContain('lang="ar"');
    expect(ar).toContain('dir="rtl"');
    expect(ar).toContain("الاتصال والإدارة");
  });

  it("shows initial loading state on the live surface", () => {
    const { fetchImpl } = makeFetch(() => ({ status: 200, body: {} }));
    const html = renderToStaticMarkup(
      createElement(ConnectAdminSurface, {
        actor: {
          actorId: "syn-actor-admin",
          actorType: "staff",
          schoolId: "syn-school-1",
          roles: ["principal"],
          scopes: ["school:syn-school-1"],
        },
        locale: "en",
        fetchImpl,
      }),
    );
    expect(visible(html)).toContain("Loading admin view");
  });

  it("stages admin mutations with CSRF and never applies directly", async () => {
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.method === "GET" && req.url.endsWith("/admin/access-matrix")) {
        return { status: 200, body: { access_matrix: { roles: [] } } };
      }
      return {
        status: 200,
        body: {
          status: "staged",
          dual_control_required: true,
          requires_second_approver: true,
          applied: false,
          approval: { id: "ap-admin", status: "PENDING_HUMAN_APPROVAL" },
        },
      };
    });
    const api = createConnectAdminApi({ fetchImpl, readCsrf: () => "csrf-admin" });
    const flag = await api.post("/admin/feature-flag", { flag: "enterprise.today.v1", enabled: true });
    const kill = await api.post("/admin/kill-switch", { engaged: true, reason: "incident" });
    const retention = await api.post("/admin/retention-policy", { data_class: "D2", retention_days: 365 });
    expect(flag.status).toBe("staged");
    expect(flag.applied).toBe(false);
    expect(kill.requires_second_approver).toBe(true);
    expect(retention.dual_control_required).toBe(true);
    const posts = calls.filter((call) => call.method === "POST");
    expect(posts.length).toBe(3);
    for (const call of posts) {
      expect(call.headers["X-CSRF-Token"]).toBe("csrf-admin");
      expect(call.credentials).toBe("include");
    }
    expect(JSON.parse(posts[0].body ?? "{}")).toMatchObject({ flag: "enterprise.today.v1", enabled: true });
    expect(JSON.parse(posts[1].body ?? "{}")).toMatchObject({ engaged: true, reason: "incident" });
    expect(JSON.parse(posts[2].body ?? "{}")).toMatchObject({ data_class: "D2", retention_days: 365 });
  });
});
