import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SkillPalette } from "./SkillPalette";
import type { SkillSummary } from "../types";

function skill(overrides: Partial<SkillSummary> = {}): SkillSummary {
  return {
    skill_id: "attendance.daily_brief",
    name: "Daily attendance brief and ladder",
    description: "Builds a daily attendance brief with evidence citations.",
    version: "1.0.0",
    status: "draft",
    active: false,
    category: "attendance",
    protected_core: true,
    autonomy_ceiling: "L2",
    slash_command: "/attendance.daily_brief",
    invoke_command: "/skill attendance.daily_brief",
    activate_command: "/skill activate attendance.daily_brief",
    info_command: "/skill info attendance.daily_brief",
    ready_to_activate: true,
    validation: {
      valid: true,
      errors: [],
      warnings: [],
      scan_findings: [],
      eval_results: [
        { case_id: "a", check: "only_read_propose_tools", passed: true, detail: "ok" },
        { case_id: "b", check: "requires_gate_approval", passed: true, detail: "ok" },
      ],
      checksum: "abc123",
    },
    rollback_available: false,
    updated_at: "2026-12-10T14:00:00+04:00",
    ...overrides,
  };
}

describe("SkillPalette", () => {
  it("renders an accessible list of skills with plain-English status and checks", () => {
    const skills = [
      skill({ status: "active", active: true }),
      skill({
        skill_id: "grades.anomaly_why",
        name: "Grade anomaly and why investigation",
        description: "Explains why scores changed.",
      }),
    ];
    const html = renderToStaticMarkup(
      createElement(SkillPalette, {
        id: "ent-ask-skill-palette",
        open: true,
        skills,
        activeIndex: 1,
        onHover: () => undefined,
        onSelect: () => undefined,
      }),
    );
    expect(html).toContain('role="listbox"');
    expect(html).toContain('aria-label="Available skills"');
    expect(html).toContain('id="ent-ask-skill-palette-grades.anomaly_why"');
    expect(html).toContain('aria-selected="true"');
    expect(html).toContain("On");
    expect(html).toContain("Ready to turn on");
    expect(html).toContain("Safety check: passed");
    expect(html).toContain("Checks: 2 of 2 passed");
    expect(html).toContain("Press Enter to turn it on");
    expect(html).toContain("Use ↑ ↓ to choose");
    expect(html).not.toContain("/skill activate attendance.daily_brief");
    expect(html).not.toContain("/attendance.daily_brief");
  });

  it("shows a short notice after activation without reopening the list", () => {
    const html = renderToStaticMarkup(
      createElement(SkillPalette, {
        id: "ent-work-skill-palette",
        open: false,
        skills: [],
        activeIndex: 0,
        notice: "Daily attendance brief and ladder is now on.",
        onHover: () => undefined,
        onSelect: () => undefined,
      }),
    );
    expect(html).toContain("Daily attendance brief and ladder is now on.");
    expect(html).not.toContain('role="listbox"');
  });
});
