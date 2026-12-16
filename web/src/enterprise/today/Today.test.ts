import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Today } from "./Today";
import type { TodayCard, TodayViewData } from "../types";

function approvalCard(overrides: Partial<TodayCard>): TodayCard {
  return {
    card_id: "today-approval-apr_000001",
    bucket: "APPROVE",
    title: "Create attendance follow-up task for Section 8B",
    summary: "Check the attendance pattern before any family follow-up is decided.",
    why_seeing_this: "Waiting for a named staff member.",
    source_type: "approval",
    source_id: "apr_000001",
    priority: 90,
    created_at: "2026-12-10T14:00:00+04:00",
    approval_id: "apr_000001",
    evidence_ids: ["ev_000009"],
    due_date: null,
    approval_status: "PENDING_HUMAN_APPROVAL",
    approval_deferred: false,
    approval_decision_reason: "",
    approval_decided_at: null,
    ...overrides,
  };
}

function viewWith(cards: TodayCard[]): TodayViewData {
  const counts: Record<string, number> = {
    APPROVE: 0,
    DECIDE_NOW: 0,
    FYI: 0,
    KEPT_LATER: 0,
    REVIEW_TODAY: 0,
    SETTLED: 0,
    WATCHING: 0,
  };
  for (const card of cards) counts[card.bucket] = (counts[card.bucket] ?? 0) + 1;
  return {
    actor_id: "syn-actor-alpha-principal",
    group_id: "syn-group-001",
    school_id: "syn-school-alpha",
    generated_at: "2026-12-10T14:00:00+04:00",
    cards,
    counts,
    empty: cards.length === 0,
    empty_message: null,
  };
}

function render(cards: TodayCard[]): string {
  return renderToStaticMarkup(createElement(Today, { view: viewWith(cards) }));
}

function cardMarkup(html: string, status: string): string {
  const marker = `data-approval-status="${status}"`;
  const markerIndex = html.indexOf(marker);
  expect(markerIndex).toBeGreaterThan(-1);
  const start = html.lastIndexOf("<li", markerIndex);
  const end = html.indexOf("</li>", markerIndex);
  return html.slice(start, end);
}

describe("Today approval sync", () => {
  it("asks for review only while an approval is waiting", () => {
    const html = render([approvalCard({})]);
    const card = cardMarkup(html, "PENDING_HUMAN_APPROVAL");
    expect(card).toContain("Review approval");
    expect(card).toContain("Waiting for approval");
    expect(card).not.toContain("View decision");
    expect(html).toContain('data-today-approve-count="1"');
  });

  it("marks an approved item as settled and never asks for review again", () => {
    const html = render([
      approvalCard({
        bucket: "SETTLED",
        priority: 10,
        approval_status: "APPROVED",
        approval_decided_at: "2026-12-10T15:30:00+04:00",
      }),
    ]);
    const card = cardMarkup(html, "APPROVED");
    expect(card).toContain("Approved");
    expect(card).toContain("View decision");
    expect(card).toContain("will not be asked for review again");
    expect(card).not.toContain("Review approval");
    expect(card).not.toContain("Waiting for approval");
    expect(html).toContain("Recently decided");
    expect(html).toContain('data-today-approve-count="0"');
  });

  it("closes a rejected item, shows the reason and offers no new review prompt", () => {
    const html = render([
      approvalCard({
        bucket: "SETTLED",
        priority: 10,
        approval_status: "REJECTED",
        approval_decision_reason: "Check the health wording with the nurse first.",
      }),
    ]);
    const card = cardMarkup(html, "REJECTED");
    expect(card).toContain("Rejected");
    expect(card).toContain("View decision");
    expect(card).toContain("nothing was sent or changed");
    expect(card).toContain("will not be asked for approval again");
    expect(card).toContain("Reason: Check the health wording with the nurse first.");
    expect(card).not.toContain("Review approval");
    expect(card).not.toContain("Waiting for approval");
  });

  it("keeps deferred items out of the waiting bucket", () => {
    const html = render([
      approvalCard({
        bucket: "KEPT_LATER",
        priority: 70,
        approval_deferred: true,
      }),
    ]);
    const card = cardMarkup(html, "PENDING_HUMAN_APPROVAL");
    expect(card).toContain("Kept for later");
    expect(card).toContain("Open kept approval");
    expect(card).toContain("not counting as waiting for approval");
    expect(card).not.toContain("Waiting for approval");
    expect(html).toContain('data-today-approve-count="0"');
  });

  it("keeps non-approval Today cards untouched", () => {
    const signal: TodayCard = {
      card_id: "sig-att-ladder-syn-stu-alpha-8b-0001",
      bucket: "REVIEW_TODAY",
      title: "Effective absence threshold reached for Synthetic Student Alpha 8B-01 (8B)",
      summary: "4 effective absence days in the term; notice stage(s): Day 3.",
      why_seeing_this:
        "Computed from 4 distinct unexcused absence dates for student syn-stu-alpha-8b-0001 in section 8B; ladder thresholds are 3 and 6 days.",
      source_type: "student_attendance_ladder",
      source_id: "syn-stu-alpha-8b-0001:8B",
      priority: 40,
      created_at: "2026-12-10T14:00:00+04:00",
      approval_id: null,
      evidence_ids: [],
      due_date: null,
    };
    const html = render([signal]);
    expect(html).toContain("View student record");
    expect(html).toContain("Attendance notice due");
    expect(html).not.toContain("Review approval");
  });
});
