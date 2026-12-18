import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { makeFetch } from "../../testSupport";
import {
  LibraryApiError,
  LibrarySurface,
  LibraryView,
  createLibraryApi,
  libraryErrorText,
  skillStatusLabel,
  type LibraryViewState,
  type SkillRecord,
} from "./LibrarySurface";

const skill: SkillRecord = {
  skill_id: "attendance-followup",
  name: "Attendance follow-up",
  description: "Draft attendance follow-up letters for review.",
  version: "1.0.0",
  status: "draft",
  category: "attendance",
  protected_core: false,
  two_key_promotion: true,
  checks: ["requires_gate_approval"],
  eval_cases: [{ case_id: "gate_required", check: "requires_gate_approval" }],
  template_text: "ignored",
  templates: ["Attendance letter"],
  references: ["MoE attendance policy"],
  skill_md: "# Procedure\nRead records, propose a letter.",
  versions: [
    { version: "0.9.0", status: "draft" },
    { version: "1.0.0", status: "review" },
  ],
};

function baseState(overrides: Partial<LibraryViewState> = {}): LibraryViewState {
  return {
    tab: "library",
    loading: false,
    busy: false,
    error: null,
    packsError: null,
    skills: [skill],
    curator: null,
    selected: null,
    packs: [],
    notice: null,
    ...overrides,
  };
}

function renderView(overrides: Partial<LibraryViewState> = {}, locale: "en" | "ar" = "en") {
  return renderToStaticMarkup(
    createElement(LibraryView, {
      state: baseState(overrides),
      locale,
      onTab: () => undefined,
      onRefresh: () => undefined,
      onOpen: () => undefined,
      onDraft: () => undefined,
      onPromote: () => undefined,
      onRollback: () => undefined,
      onImportPack: () => undefined,
      onCloseSkill: () => undefined,
    }),
  );
}

function visible(html: string): string {
  return html.replace(/<[^>]*>/g, " ");
}

describe("LibrarySurface", () => {
  it("renders skill cards with status and protected-core badges", () => {
    const html = renderView({
      skills: [
        skill,
        { ...skill, skill_id: "core-skill", name: "Core skill", protected_core: true, status: "active" },
      ],
    });
    expect(html).toContain("Attendance follow-up");
    expect(html).toContain("Draft");
    expect(html).toContain("Protected core");
    expect(html).toContain("Create a skill draft");
    expect(html).not.toContain("undefined");
    expect(visible(renderView({ selected: skill }))).toContain("Request promotion");
  });

  it("renders the skill detail with checks, evals, procedure, versions and two-key notice", () => {
    const html = renderView({ selected: skill });
    expect(html).toContain("Attendance follow-up");
    expect(html).toContain("requires_gate_approval");
    expect(html).toContain("Two-key promotion required");
    expect(html).toContain("Procedure");
    expect(html).toContain("0.9.0");
    expect(html).toContain("MoE attendance policy");
    expect(html).toContain("Review note");
  });

  it("renders empty, loading and refusal states in plain language", () => {
    expect(visible(renderView({ skills: [] }))).toContain("No skills are available to your role yet.");
    expect(visible(renderView({ loading: true }))).toContain("Loading skills and templates");
    const refusal = new LibraryApiError("TWO_KEY_REQUIRED", 409, true);
    const html = renderView({ error: refusal });
    expect(html).toContain('data-refusal-code="TWO_KEY_REQUIRED"');
    expect(visible(html)).toContain("needs a second named approver");
    expect(visible(html)).not.toContain("TWO_KEY_REQUIRED");
    expect(libraryErrorText(new LibraryApiError("FEATURE_DISABLED", 403, true), "en")).toContain(
      "not enabled",
    );
    expect(libraryErrorText(refusal, "ar")).toContain("مسؤول ثانٍ");
  });

  it("renders curator and marketplace tabs with honest unavailable state", () => {
    const curator = renderView({
      tab: "curator",
      curator: {
        skills: { "attendance-followup": skill },
        duplicates: [{ category: "attendance", name: "Attendance", skill_ids: ["a", "b"] }],
        stale_candidates: ["attendance-followup"],
      },
    });
    expect(curator).toContain("Curator review");
    expect(curator).toContain("Stale candidates");
    expect(curator).toContain("Duplicate groups");
    expect(curator).toContain("attendance-followup");

    const unavailable = renderView({
      tab: "marketplace",
      packsError: new LibraryApiError("MARKETPLACE_VERIFICATION_UNAVAILABLE", 503, true),
    });
    expect(unavailable).toContain("cannot verify pack signatures");
    expect(unavailable).toContain("Import a signed pack");
    expect(unavailable).not.toContain("Install as draft\" checked");
    const pack = renderView({
      tab: "marketplace",
      packs: [
        {
          pack_id: "attendance-pack",
          version: "1.0.0",
          title: "Attendance Pack",
          scope: "school",
          skills: [{ skill_id: "a" }],
          key_id: "key-1",
        },
      ],
    });
    expect(pack).toContain("Attendance Pack");
    expect(pack).toContain("key-1");
  });

  it("renders Arabic right-to-left copy", () => {
    const html = renderView({}, "ar");
    expect(html).toContain('lang="ar"');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain("المكتبة والمهارات");
    expect(skillStatusLabel("active", "ar")).toBe("نشطة");
    expect(skillStatusLabel("unknown-status", "en")).toBe("unknown-status");
  });

  it("exposes initial loading state from the live surface", () => {
    const { fetchImpl } = makeFetch(() => ({ status: 200, body: { skills: [], count: 0 } }));
    const html = renderToStaticMarkup(
      createElement(LibrarySurface, {
        actor: {
          actorId: "syn-actor-lib",
          actorType: "staff",
          schoolId: "syn-school-1",
          roles: ["principal"],
          scopes: ["school:syn-school-1"],
        },
        locale: "en",
        fetchImpl,
      }),
    );
    expect(visible(html)).toContain("Loading skills and templates");
  });

  it("calls the skills API with CSRF on mutations and parses responses", async () => {
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.url.endsWith("/skills") && req.method === "GET") {
        // Backend list/detail records wrap package fields under `package`.
        return {
          status: 200,
          body: {
            skills: [
              {
                package: { ...skill, skill_id: "attendance-followup" },
                status: "draft",
                eval_report: { valid: true, errors: [] },
              },
            ],
            count: 1,
          },
        };
      }
      if (req.url.endsWith("/skills/curator")) {
        return { status: 200, body: { skills: {}, duplicates: [], stale_candidates: [] } };
      }
      if (req.url.endsWith("/skills/draft")) {
        return { status: 201, body: { ...skill, skill_id: "new-skill", status: "draft" } };
      }
      if (req.url.endsWith("/skills/attendance-followup/promote")) {
        return { status: 200, body: { skill_id: "attendance-followup", status: "review" } };
      }
      if (req.url.endsWith("/skills/attendance-followup/rollback")) {
        return { status: 200, body: { skill_id: "attendance-followup", status: "draft" } };
      }
      if (req.url.endsWith("/marketplace/packs")) {
        return { status: 503, body: { status: "error", code: "MARKETPLACE_VERIFICATION_UNAVAILABLE", message: "unavailable" } };
      }
      return { status: 404, body: { code: "NOT_FOUND", message: "missing" } };
    });
    const api = createLibraryApi({ fetchImpl, readCsrf: () => "csrf-token" });
    const skills = await api.listSkills();
    expect(skills[0].skill_id).toBe("attendance-followup");
    expect(skills[0].name).toBe("Attendance follow-up");
    expect(skills[0].status).toBe("draft");
    expect((await api.curator()).stale_candidates).toEqual([]);
    await api.draftSkill({ name: "New skill", description: "desc", category: "general" });
    await api.promoteSkill("attendance-followup", "looks good");
    await api.rollbackSkill("attendance-followup", "revert");
    await expect(api.listPacks()).rejects.toMatchObject({
      code: "MARKETPLACE_VERIFICATION_UNAVAILABLE",
    });
    const postCalls = calls.filter((call) => call.method === "POST");
    expect(postCalls.length).toBe(3);
    for (const call of postCalls) {
      expect(call.headers["X-CSRF-Token"]).toBe("csrf-token");
      expect(call.credentials).toBe("include");
    }
    expect(JSON.parse(postCalls[0].body ?? "{}")).toMatchObject({
      name: "New skill",
      scope_level: "school",
    });
    expect(JSON.parse(postCalls[1].body ?? "{}")).toMatchObject({
      target_status: "active",
      note: "looks good",
    });
  });
});
