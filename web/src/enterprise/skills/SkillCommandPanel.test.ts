import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SkillCommandPanel } from "./SkillCommandPanel";
import type { SkillCommandPayload, SkillSummary } from "../types";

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

function payload(overrides: Partial<SkillCommandPayload> = {}): SkillCommandPayload {
  return {
    kind: "skill_list",
    command: "/skills",
    message: "You have 2 skills: 1 active and 1 draft.",
    mode: "ask",
    skills: [
      skill(),
      skill({
        skill_id: "grades.anomaly_why",
        name: "Grade anomaly and why investigation",
        status: "active",
        active: true,
        slash_command: "/grades.anomaly_why",
        invoke_command: "/skill grades.anomaly_why",
        activate_command: "/skill activate grades.anomaly_why",
      }),
    ],
    ...overrides,
  };
}

describe("SkillCommandPanel", () => {
  it("shows plain-English skill status, checks and actions", () => {
    const calls: string[] = [];
    const html = renderToStaticMarkup(
      createElement(SkillCommandPanel, {
        payload: payload(),
        mode: "ask",
        onRunCommand: (command: string) => calls.push(command),
      }),
    );
    expect(html).toContain('data-skill-panel-kind="skill_list"');
    expect(html).toContain('data-skill-id="attendance.daily_brief"');
    expect(html).toContain('data-skill-status="draft"');
    expect(html).toContain("Ready to turn on");
    expect(html).toContain("On");
    expect(html).toContain("Safety check: passed");
    expect(html).toContain("Practice checks: 2 of 2 passed");
    expect(html).toContain("See what was checked");
    expect(html).toContain("Only reads and suggests");
    expect(html).toContain("A named person must approve every action");
    expect(html).toContain("Turn on");
    expect(html).toContain("Use in Ask");
    expect(html).toContain("waiting for review");
    expect(html).not.toContain("/skill activate attendance.daily_brief");
    expect(html).not.toContain("Security scan");
    expect(html).not.toContain("Evals:");
    expect(html).not.toContain("Ceiling");
    expect(calls).toEqual([]);
  });

  it("shows blocking safety issues in plain English without bare machine codes", () => {
    const bad = skill({
      ready_to_activate: false,
      validation: {
        valid: false,
        errors: ["security/PII scan failed"],
        warnings: [],
        scan_findings: ["pii_pattern_detected"],
        eval_results: [
          { case_id: "safe", check: "no_secrets_pii", passed: false, detail: "failed" },
        ],
        checksum: "",
      },
    });
    const html = renderToStaticMarkup(
      createElement(SkillCommandPanel, {
        payload: payload({
          kind: "refused",
          message: "I couldn't activate Bad skill because it did not pass the security scan.",
          skills: [bad],
          skill: bad,
          refusal: {
            code: "SKILL_INVALID",
            message: "I couldn't activate Bad skill.",
            missing: ["personal or sensitive data pattern found in the skill package"],
            next_steps: ["Fix the draft and run /skill activate again"],
          },
        }),
        mode: "work",
        onRunCommand: () => undefined,
      }),
    );
    expect(html).toContain("Safety check: failed");
    expect(html).toContain("Personal or sensitive details were found inside");
    expect(html).toContain("Nothing was turned on or run");
    expect(html).toContain("Check again");
    expect(html).toContain("has not passed its safety checks");
    expect(html).not.toContain(">SKILL_INVALID<");
    expect(html).not.toContain("Fix the draft and run /skill activate");
  });

  it("offers Use in Ask and Use in Work in the live Skill Library", () => {
    const used: [string, string][] = [];
    const html = renderToStaticMarkup(
      createElement(SkillCommandPanel, {
        payload: payload({
          skills: [skill({ status: "active", active: true, ready_to_activate: true })],
        }),
        mode: "ask",
        onRunCommand: () => undefined,
        onUseCommand: (item, mode) => used.push([item.skill_id, mode]),
      }),
    );
    expect(html).toContain("Use in Ask");
    expect(html).toContain("Use in Work");
    expect(used).toEqual([]);
  });
});
