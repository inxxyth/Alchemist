import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { InvestigationCanvas } from "./InvestigationCanvas";
import type { InvestigationArtifact } from "../types";

function baseArtifact(topic: string, title: string): InvestigationArtifact {
  return {
    artifact_id: `inv-${topic}`,
    version: "1.0",
    topic,
    title,
    status: "complete",
    trigger_source: "human_question",
    created_at: "2026-12-10T14:00:00+04:00",
    as_of: "2026-12-10T14:00:00+04:00",
    scope: { grade: "7" },
    assumptions: ["Metric definitions come from the registry."],
    metric_definitions: [
      {
        metric_id: "sample_metric",
        version: "1.0",
        title: "Sample metric",
        definition: "Deterministic definition.",
        unit: "percent",
        aggregation: "mean",
        required_entities: ["Student"],
      },
    ],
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
        title: "KPI tiles",
        data: {
          tiles: [
            {
              label: "Current",
              value: 88.5,
              unit: "%",
              evidence_id: "ev_000001",
            },
          ],
        },
      },
      {
        id: "drivers",
        kind: "driver_bars",
        title: "Driver bars",
        data: {
          bars: [
            {
              label: "Section A",
              value: -4.5,
              unit: "pts",
              evidence_id: "ev_000002",
              suppressed: false,
            },
            {
              label: "Subgroup",
              value: null,
              unit: "pts",
              evidence_id: null,
              suppressed: true,
              suppressed_reason: "small_cell_suppression",
            },
          ],
        },
      },
      {
        id: "trend",
        kind: "trend_vs_control",
        title: "Trend vs control",
        data: {
          points: [
            {
              label: "Week 1",
              value: 88.5,
              control_value: 90.1,
              evidence_id: "ev_000003",
              control_evidence_id: "ev_000004",
              suppressed: false,
            },
          ],
          value_label: "Target",
          control_label: "Control",
        },
      },
    ],
    hypotheses: [
      {
        rank: 1,
        statement: "A data-quality gap explains part of the change.",
        evidence_grade: "B",
        confidence: "medium",
        rationale: "Unmarked sessions were found.",
        evidence_ids: ["ev_000001"],
      },
    ],
    findings: [
      {
        id: "headline",
        text: "The metric moved by -4.5 points.",
        evidence_ids: ["ev_000001"],
      },
    ],
    caveats: ["Correlation is not causation."],
    evidence_ledger: [
      {
        evidence_id: "ev_000001",
        metric_id: "sample_metric",
        metric_version: "1.0",
        query_id: "qry_000001",
        query_plan_hash: "planhash",
        source_system: "csdm-silver",
        source_scope: {},
        as_of: "2026-12-10T14:00:00+04:00",
        row_range_or_aggregate_hash: "agghash",
        access_check: {},
        calculation: "deterministic sum",
        value: 88.5,
        unit: "percent",
        caveats: [],
        citations: [],
      },
    ],
    actions: [
      {
        action_id: "act-1",
        action_type: "followup_task",
        action_class: "INTERNAL_WRITE",
        autonomy_level: "L2",
        title: "Create a follow-up task",
        destination: "internal://work-queue",
        owner_role: "principal",
        effort: "15 minutes",
        expected_effect: "Task created",
        rationale: "Review the change.",
        evidence_ids: ["ev_000001"],
        recipients: [],
        payload: {},
      },
    ],
    follow_up: {
      metric_id: "sample_metric",
      recheck_after_days: 14,
      status: "proposed_subscription",
    },
  };
}

describe("InvestigationCanvas generic renderer", () => {
  it("renders two different topics from the same schema", () => {
    const attendance = renderToStaticMarkup(
      createElement(InvestigationCanvas, {
        artifact: baseArtifact("attendance", "Why did attendance change?"),
      }),
    );
    const assessment = renderToStaticMarkup(
      createElement(InvestigationCanvas, {
        artifact: baseArtifact("assessment", "Why did assessment scores change?"),
      }),
    );
    for (const html of [attendance, assessment]) {
      for (const section of [
        "findings",
        "kpi_tiles",
        "driver_bars",
        "trend_vs_control",
        "hypotheses",
        "caveats",
        "data_quality",
        "evidence_ledger",
        "actions",
        "metric_definitions",
        "follow_up",
      ]) {
        expect(html).toContain(`data-section="${section}"`);
      }
      expect(html).toContain("88.50 %");
      expect(html).toContain("Section A");
      expect(html).toContain("Suppressed — small cell value hidden");
      expect(html).toContain('data-suppressed="true"');
      expect(html).toContain("ev_000001");
      expect(html).toContain("Aggregate hash");
      expect(html).toContain("Stages through the Gate only");
      expect(html).toContain("Ranked hypotheses");
      expect(html).toContain("Nothing is sent or written from this card.");
    }
    expect(attendance).toContain('data-topic="attendance"');
    expect(attendance).toContain("Why did attendance change?");
    expect(assessment).toContain('data-topic="assessment"');
    expect(assessment).toContain("Why did assessment scores change?");
  });

  it("renders a justified refusal with the code only as a data attribute", () => {
    const html = renderToStaticMarkup(
      createElement(InvestigationCanvas, {
        refusal: {
          status: "refused",
          code: "STALE_DATA",
          message:
            "I can't give you a reliable answer because the source data for this question is out of date.",
          missing: ["a fresh attendance sync"],
          next_steps: ["Refresh the attendance sync", "Then re-run the investigation"],
        },
      }),
    );
    expect(html).toContain("I can&#x27;t give you a reliable answer");
    expect(html).toContain("a fresh attendance sync");
    expect(html).toContain("Refresh the attendance sync");
    expect(html).toContain('data-refusal-code="STALE_DATA"');
    expect(html).not.toContain(">STALE_DATA<");
    expect(html).not.toContain("<h3>STALE_DATA</h3>");
    expect(html).not.toContain("decorative");
  });

  it("shows an explicit empty state without an artifact", () => {
    const html = renderToStaticMarkup(createElement(InvestigationCanvas, {}));
    expect(html).toContain("No investigation artifact is loaded");
  });
});
