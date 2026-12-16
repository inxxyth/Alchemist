import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { AnswerView } from "./AnswerView";
import type { InvestigationArtifact } from "../types";

function sampleArtifact(): InvestigationArtifact {
  return {
    artifact_id: "inv-sample",
    version: "1.0",
    topic: "attendance",
    title: "Why did attendance change?",
    status: "complete",
    trigger_source: "human_question",
    created_at: "2026-12-10T14:00:00+04:00",
    as_of: "2026-12-10T14:00:00+04:00",
    scope: { grade: "7" },
    assumptions: ["Metric definitions come from the registry."],
    metric_definitions: [],
    data_quality: [
      {
        code: "UNMARKED_SESSIONS",
        severity: "medium",
        dataset: "attendance",
        message: "Two sessions are unmarked.",
        remediation: "Backfill sessions.",
        affected_scope: {},
      },
    ],
    decompositions: [
      {
        id: "kpi",
        kind: "kpi_tiles",
        title: "Attendance rate",
        data: {
          tiles: [
            { label: "Current", value: 88.5, unit: "%", evidence_id: "ev_000001" },
            { label: "Baseline", value: 92.0, unit: "%", evidence_id: "ev_000002" },
            { label: "Change", value: -3.5, unit: "pts", evidence_id: "ev_000003" },
          ],
        },
      },
      {
        id: "drivers",
        kind: "driver_bars",
        title: "Change by section",
        data: {
          bars: [
            {
              label: "7B",
              value: -6.2,
              unit: "pts",
              evidence_id: "ev_000004",
              suppressed: false,
            },
          ],
        },
      },
    ],
    hypotheses: [
      {
        rank: 1,
        statement: "Most of the change is in one section.",
        evidence_grade: "A",
        confidence: "high",
        rationale: "Each section was compared directly.",
        evidence_ids: ["ev_000004"],
      },
    ],
    findings: [
      {
        id: "headline",
        text: "Grade 7 attendance moved from 92.0% to 88.5%, a change of -3.5 percentage points.",
        evidence_ids: ["ev_000001"],
      },
    ],
    caveats: [],
    evidence_ledger: [],
    actions: [
      {
        action_id: "followup",
        action_type: "attendance_followup_task",
        action_class: "INTERNAL_WRITE",
        autonomy_level: "L2",
        title: "Create an attendance follow-up task",
        destination: "internal://work-queue",
        owner_role: "attendance_officer",
        effort: "15 minutes",
        expected_effect: "Task created for a named person",
        rationale: "Check the pattern in the most affected section.",
        evidence_ids: ["ev_000004"],
        recipients: [],
        payload: {},
      },
    ],
    follow_up: {},
  };
}

describe("AnswerView response style", () => {
  it("renders the shared answer-first structure with plain language", () => {
    const html = renderToStaticMarkup(
      createElement(AnswerView, {
        artifact: sampleArtifact(),
        createdAt: "2026-12-10T14:00:00+04:00",
        interpretation: "I compared attendance across sections.",
        steps: ["Read the attendance records", "Compared the sections"],
        plannerMeta: { provider: "openrouter", model: "qwen/qwen4-35b-a3b" },
        approvalIds: ["apr_000001"],
        followUps: ["Compare another grade"],
        onFollowUp: () => undefined,
        onOpenCanvas: () => undefined,
      }),
    );
    expect(html).toContain("Planned with AI · Qwen 4 35B A3B");
    expect(html).toContain("How Alan read this:");
    expect(html).toContain("88.50%");
    expect(html).toContain("Where the change happened");
    expect(html).toContain("Section 7B");
    expect(html).toContain("What might explain it");
    expect(html).toContain("Strong evidence");
    expect(html).toContain("Check these records first");
    expect(html).toContain("What you can do next");
    expect(html).toContain("Nothing is sent or changed until a named staff member approves it.");
    expect(html).toContain("Waiting for approval");
    expect(html).toContain("How Alan worked · 2 steps");
    expect(html).toContain("Open everything Alan checked");
    expect(html).toContain("<button");
    expect(html).not.toContain("PENDING_HUMAN_APPROVAL");
    expect(html).not.toContain("INTERNAL_WRITE");
    expect(html).not.toContain("<code>ev_");
  });
});
