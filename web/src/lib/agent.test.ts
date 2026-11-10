import { describe, expect, it } from "vitest";
import type { AgentRun, AgentStep, Health } from "../api/types";
import {
  approvalHref,
  evidencePaths,
  guardrailRows,
  offlineLabel,
  phaseTone,
  planSummary,
  statusTone,
  unapprovedWriteCount,
} from "./agent";

function step(partial: Partial<AgentStep> & Pick<AgentStep, "step_no" | "phase">): AgentStep {
  return { status: "EXECUTED", evidence: [], observation: {}, ...partial };
}

const refusal: AgentRun = {
  run_id: "r-refused",
  school_id: "default",
  goal: "What is our carbon footprint?",
  status: "REFUSED",
  plan: [{ step: 1, tool: "attendance.classify" }],
  plan_version: 1,
  refusal_code: "NO_EVIDENCE",
  refusal_reason: "No admissible evidence source",
  steps_used: 0,
  max_steps: 8,
  llm_calls: 0,
  max_llm_calls: 6,
  steps: [step({ step_no: 1, phase: "PLAN", status: "REFUSED" })],
};

const hero: AgentRun = {
  run_id: "r-hero",
  school_id: "default",
  goal: "Why did Grade 7 attendance drop this term, and what should we do?",
  status: "AWAITING_HUMAN",
  plan: [1, 2, 3, 4, 5].map((n) => ({ step: n })),
  plan_version: 2,
  steps_used: 5,
  max_steps: 8,
  llm_calls: 0,
  max_llm_calls: 6,
  steps: [
    step({
      step_no: 1,
      phase: "PLAN",
      observation: { plan_version: 1, plan: [{ step: 1 }, { step: 2 }] },
    }),
    step({
      step_no: 4,
      phase: "REVISE",
      observation: { plan_version: 2 },
    }),
    step({
      step_no: 9,
      phase: "PROPOSE",
      status: "PROPOSED",
      tool: "notification.draft",
      approval_id: "ACT-0056",
      observation: {
        approval_id: "ACT-0056",
        guardrails: {
          target: "Parent (email)",
          curfew: {
            active: true,
            allowed_now: false,
            held_until: "07:00",
            window: "20:00-07:00 GST",
            reason: "UAE_SCHOOL_CURFEW_2000_0700_GST",
          },
          pii_scrubbed: ["EID", "Phone"],
          dom_readback: null,
          save_clicked: null,
        },
      },
    }),
  ],
};

describe("agent trace helpers", () => {
  it("summarises the plan and its versions from trace rows", () => {
    expect(planSummary(hero)).toBe("5 steps (v1→v2)");
    expect(planSummary(refusal)).toBe("1 steps (v1)");
    expect(planSummary({ ...hero, plan_version: 1, steps: [] })).toBe(
      "5 steps (v1)",
    );
  });

  it("links an awaiting approval into the existing inbox hash", () => {
    expect(approvalHref("ACT-0056")).toBe("/approvals#ACT-0056");
  });

  it("renders the invariant gate in the reference order", () => {
    const rows = guardrailRows(hero, refusal);
    expect(rows.map((row) => row.label)).toEqual([
      "Staged",
      "Target",
      "Curfew",
      "PII Scrubbed",
      "DOM Readback",
      "save_clicked",
      "Status",
      "Unapproved Writes",
      "Ungrounded",
    ]);
    expect(rows.map((row) => row.value)).toEqual([
      "Approval #ACT-0056",
      "Parent (email)",
      "Held until 07:00",
      "EID + Phone",
      "— (no portal staged)",
      "—",
      "AWAITING_HUMAN",
      "0",
      '("What is our carbon footprint?") → REFUSED / NO_EVIDENCE',
    ]);
  });

  it("shows portal readback when the proposal staged a portal", () => {
    const portalStep = step({
      step_no: 3,
      phase: "PROPOSE",
      status: "PROPOSED",
      approval_id: "ACT-0100",
      observation: {
        approval_id: "ACT-0100",
        guardrails: {
          target: "ADEK eSIS",
          curfew: { active: false, window: "20:00-07:00 GST" },
          pii_scrubbed: ["EID", "Phone"],
          dom_readback: "6/6 fields",
          save_clicked: false,
        },
      },
    });
    const run = { ...hero, steps: [portalStep] };
    const byLabel = Object.fromEntries(
      guardrailRows(run, null).map((row) => [row.label, row.value]),
    );
    expect(byLabel["DOM Readback"]).toBe("6/6 fields");
    expect(byLabel["save_clicked"]).toBe("FALSE");
    expect(byLabel["Curfew"]).toBe("Clear now (window 20:00-07:00 GST)");
  });

  it("counts only outbox writes as unapproved writes", () => {
    expect(unapprovedWriteCount(hero.steps ?? [])).toBe(0);
    expect(
      unapprovedWriteCount([
        step({ step_no: 1, phase: "PROPOSE", outbox_id: 41 }),
      ]),
    ).toBe(1);
  });

  it("deduplicates four-hop evidence paths", () => {
    const evidence = {
      kind: "student_risk",
      id: "path:1:CHRONIC_ATTENDANCE:4",
      path: ["Student:1", "RiskFlag:CHRONIC_ATTENDANCE", "Standard:4", "Policy:P"],
    };
    const paths = evidencePaths([
      step({ step_no: 1, phase: "ACT", evidence: [evidence] }),
      step({ step_no: 2, phase: "OBSERVE", evidence: [evidence] }),
    ]);
    expect(paths).toHaveLength(1);
    expect(paths[0].path).toEqual(evidence.path);
  });

  it("labels offline mode from /health, never from a constant", () => {
    const offline = {
      status: "healthy",
      postgres: "connected",
      neo4j: "connected",
      llm: { external_allowed: false },
    } as Health;
    const live = {
      ...offline,
      llm: { external_allowed: true },
    } as Health;
    expect(offlineLabel(offline)).toBe("100% offline (MSOE_LLM_EXTERNAL=off)");
    expect(offlineLabel(live)).toBe("Live inference available");
    expect(offlineLabel(null)).toBe("Inference mode unknown");
  });

  it("prefers the derived /health offline block over the raw LLM flag", () => {
    const withBlock = {
      status: "healthy",
      postgres: "connected",
      neo4j: "connected",
      llm: { external_allowed: false },
      offline: {
        active: true,
        profile: "offline",
        label: "100% offline (MSOE_LLM_EXTERNAL=off)",
        components: {
          inference: "local",
          host: "synthetic",
          graph: "python fallback",
        },
        egress: [],
      },
    } as Health;
    expect(offlineLabel(withBlock)).toBe("100% offline (MSOE_LLM_EXTERNAL=off)");
    const onlineBlock = {
      ...withBlock,
      offline: {
        ...withBlock.offline!,
        active: false,
        profile: "online",
        label: "Online — host adapter 'orisor' is a live school system",
        egress: ["host adapter 'orisor' is a live school system"],
      },
    } as Health;
    expect(offlineLabel(onlineBlock)).toBe(
      "Online — host adapter 'orisor' is a live school system",
    );
  });

  it("maps phases and terminal statuses to the existing tones", () => {
    expect(phaseTone("PLAN", "EXECUTED")).toBe("neutral");
    expect(phaseTone("REVISE", "EXECUTED")).toBe("warning");
    expect(phaseTone("PROPOSE", "PROPOSED")).toBe("warning");
    expect(phaseTone("ACT", "REFUSED")).toBe("critical");
    expect(statusTone("AWAITING_HUMAN")).toBe("warning");
    expect(statusTone("REFUSED")).toBe("critical");
    expect(statusTone("SUCCEEDED")).toBe("good");
  });
});
