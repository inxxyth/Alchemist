// The proactive rail's pure contract: plain fallbacks, honest status labels,
// a stable age and the context line a follow-up run receives.

import { describe, expect, it } from "vitest";
import {
  caughtContext,
  caughtFreshness,
  caughtStatus,
  caughtSuggestions,
  detailOf,
  domainOf,
  groupCaughtEvents,
  headlineOf,
  isVisible,
  relativeTime,
  unseenEvents,
} from "./caught";

const NOW = Date.parse("2026-12-08T12:00:00Z");

describe("caught event wording", () => {
  it("keeps the server headline and falls back without inventing a fact", () => {
    expect(headlineOf({ headline: "A student is in the clinic" })).toBe(
      "A student is in the clinic",
    );
    expect(headlineOf({})).toBe("Something changed at school");
    expect(detailOf({ detail: "A visit is open." })).toBe("A visit is open.");
    expect(detailOf({})).toBe("I saved it here so it does not get lost.");
  });

  it("maps a source or an event type to the same domain", () => {
    expect(domainOf({ domain: "clinic", source: "clinic", event_type: "" })).toBe(
      "clinic",
    );
    expect(domainOf({ source: "sis", event_type: "attendance.sync.completed" })).toBe(
      "attendance",
    );
    expect(domainOf({ source: "", event_type: "grading.submission.received" })).toBe(
      "grading",
    );
    expect(domainOf({ source: "unknown", event_type: "other.changed" })).toBe(
      "general",
    );
  });

  it("hides ignored events but keeps every other status", () => {
    expect(isVisible({ status: "IGNORED" })).toBe(false);
    expect(isVisible({ status: "PENDING" })).toBe(true);
    expect(isVisible({ status: "PROCESSED" })).toBe(true);
  });
});

describe("caught status labels", () => {
  it("names the next human step, not the internal run state", () => {
    expect(
      caughtStatus({
        status: "PENDING",
        goal_status: null,
        goal_id: null,
        event_type: "clinic.episode.opened",
      }),
    ).toEqual({ label: "Waiting for you", tone: "attention" });
    expect(
      caughtStatus({
        status: "PENDING",
        goal_status: null,
        goal_id: null,
        event_type: "approval.decided",
      }),
    ).toEqual({ label: "Noted", tone: "calm" });
    expect(caughtStatus({ status: "PROCESSING", goal_status: null, goal_id: null }))
      .toEqual({ label: "Looking now", tone: "warning" });
    expect(
      caughtStatus({
        status: "PROCESSED",
        goal_status: "WAITING_APPROVAL",
        goal_id: "g1",
      }),
    ).toEqual({ label: "Waiting for your approval", tone: "warning" });
    expect(
      caughtStatus({
        status: "PROCESSED",
        goal_status: "SUCCEEDED",
        goal_id: "g1",
      }),
    ).toEqual({ label: "I looked into it", tone: "good" });
    expect(caughtStatus({ status: "FAILED", goal_status: null, goal_id: null }))
      .toEqual({ label: "I couldn't finish", tone: "critical" });
  });
});

describe("caught age", () => {
  it("reads as a notification, not a timestamp", () => {
    expect(relativeTime(new Date(NOW - 30_000).toISOString(), NOW)).toBe(
      "just now",
    );
    expect(relativeTime(new Date(NOW - 5 * 60_000).toISOString(), NOW)).toBe(
      "5 min ago",
    );
    expect(relativeTime(new Date(NOW - 3 * 3_600_000).toISOString(), NOW)).toBe(
      "3 hrs ago",
    );
    expect(relativeTime("2026-12-07T12:00:00Z", NOW)).toBe("Yesterday");
    expect(relativeTime("2026-12-04T12:00:00Z", NOW)).toBe("4 Dec");
  });

  it("omits an unreadable age instead of guessing", () => {
    expect(relativeTime("not a date", NOW)).toBe("");
    expect(relativeTime(null, NOW)).toBe("");
  });

  it("reserves 'just caught' for something that did just happen", () => {
    expect(
      caughtFreshness(new Date(NOW - 2 * 60_000).toISOString(), NOW),
    ).toBe("fresh");
    expect(
      caughtFreshness(new Date(NOW - 20 * 60_000).toISOString(), NOW),
    ).toBe("recent");
    expect(caughtFreshness("2026-12-05T12:00:00Z", NOW)).toBe("recent");
    expect(caughtFreshness(null, NOW)).toBe("recent");
  });
});

describe("caught follow-up context", () => {
  it("gives the run the card facts and stays bounded", () => {
    const context = caughtContext({
      headline: "A student is in the clinic",
      detail: "The clinic marked it as urgent and it is waiting for review.",
      domain: "clinic",
    });
    expect(context).toContain("a clinic visit");
    expect(context).toContain("A student is in the clinic");
    expect(context).toContain("urgent");
    expect(context.length).toBeLessThanOrEqual(580);
  });

  it("keeps one card per event type so no domain is pushed off the rail", () => {
    const events = [
      { event_id: 10, event_type: "grading.submission.received", headline: "New work" },
      { event_id: 9, event_type: "grading.submission.received", headline: "New work" },
      { event_id: 8, event_type: "clinic.episode.opened", headline: "Clinic visit" },
      { event_id: 7, event_type: "grading.submission.received", headline: "New work" },
    ];
    const groups = groupCaughtEvents(events);
    expect(groups.map((group) => group.event.event_id)).toEqual([10, 8]);
    expect(groups[0].count).toBe(3);
    expect(groups[0].events.map((event) => event.event_id)).toEqual([10, 9, 7]);
    expect(groups[1].count).toBe(1);
  });

  it("counts only events the browser has not seen", () => {
    const events = [{ event_id: 1 }, { event_id: 2 }, { event_id: 3 }];
    expect(unseenEvents(events, new Set([1, 3]))).toEqual([{ event_id: 2 }]);
  });

  it("offers grounded next moves instead of an empty chat", () => {
    expect(caughtSuggestions("clinic")).toContain("Summarise the clinic visit");
    expect(caughtSuggestions("attendance")).toContain("Find the attendance pattern");
    expect(caughtSuggestions("unknown")).toEqual([
      "What changed?",
      "Does it need action?",
    ]);
  });
});
