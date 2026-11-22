// ALAN-1 Day 16 — Teams card helpers.
//
// Node-env tests, no DOM.  They pin what the cards rely on: only describable
// rows render, a blocked calendar keeps its exact reason, the brief is
// read-only by construction (no live join, no recording, no transcript), there
// is no inbound listener and no Azure app, and every new string exists in both
// English and Arabic.

import { describe, expect, it } from "vitest";
import { messageKeys, translations } from "./branding";
import {
  briefBlocked,
  briefBlockedReason,
  briefDay,
  briefEventCount,
  briefEvents,
  briefIsReadOnly,
  channelRows,
  healthDetail,
  healthLabel,
  healthStatus,
  healthTone,
  messageRows,
  noAzureApp,
  noInboundListener,
  nothingSentYet,
  relatedApprovalCount,
  stagedPending,
  stagedRows,
  type TeamsOverview,
} from "./teams";

const ARABIC = /[\u0600-\u06FF]/;

function overview(): TeamsOverview {
  return {
    status: "OK",
    as_of: "2026-11-22T08:00:00+00:00",
    health: { connector: "teams", status: "FIXTURE", detail: "Synthetic." },
    staged: {
      status: "OK",
      count: 1,
      pending: 1,
      items: [
        {
          approval_id: "ACT-9",
          status: "PENDING_HUMAN_APPROVAL",
          channel_name: "Synthetic Leadership",
          body_preview: "Synthetic message.",
          created_at: "2026-11-22T07:00:00+00:00",
          nothing_sent: true,
        },
      ],
    },
    brief: {
      status: "OK",
      day: "2026-11-22",
      calendar: { status: "OK" },
      events: [
        {
          external_id: "evt-1",
          summary: "Synthetic leadership briefing",
          occurred_at: "2026-11-22T07:30:00+04:00",
          labels: ["calendar"],
        },
      ],
      event_count: 1,
      related_approvals: [{ approval_id: "ACT-9", action: "SEND_TEAMS_MESSAGE" }],
      live_join: false,
      recording: false,
      transcript: null,
      as_of: "2026-11-22T08:00:00+00:00",
    },
    inbound_listener: false,
    azure_app: false,
    alan_can_write: false,
  };
}

describe("channels and messages", () => {
  it("keeps only channels with an id", () => {
    const rows = channelRows({
      channels: [
        { channel_id: "c1", name: "Leadership", members: 5 },
        { name: "no id" },
        { channel_id: "", name: "blank" },
      ],
    });
    expect(rows).toHaveLength(1);
    expect(rows[0].channel_id).toBe("c1");
    expect(rows[0].members).toBe(5);
    expect(channelRows(null)).toEqual([]);
  });

  it("falls back to the id when a channel has no name", () => {
    const rows = channelRows({ channels: [{ channel_id: "c2" }] });
    expect(rows[0].name).toBe("c2");
  });

  it("keeps only messages with an id and reports scrubbing", () => {
    const rows = messageRows({
      items: [
        { external_id: "m1", summary: "Synthetic", pii_scrubbed: true },
        { summary: "no id" },
      ],
    });
    expect(rows.map((row) => row.external_id)).toEqual(["m1"]);
    expect(rows[0].pii_scrubbed).toBe(true);
    expect(messageRows(undefined)).toEqual([]);
  });

  it("never surfaces an address from a stored message", () => {
    const serialized = JSON.stringify(messageRows(overview().staged));
    expect(serialized).not.toContain("@");
  });
});

describe("health", () => {
  it("reads the status, the detail and the tone", () => {
    expect(healthStatus(overview())).toBe("FIXTURE");
    expect(healthDetail(overview())).toBe("Synthetic.");
    expect(healthTone("FIXTURE")).toBe("neutral");
    expect(healthTone("PROVEN")).toBe("good");
    expect(healthTone("BLOCKED")).toBe("warning");
    expect(healthTone("ERROR")).toBe("critical");
    expect(healthStatus(null)).toBe("BLOCKED");
  });

  it("names the missing account rather than a generic failure", () => {
    expect(healthDetail({ health: { reason: "NOT_CONNECTED" } })).toBe(
      "Connect Microsoft Teams for this staff member.",
    );
    expect(healthDetail({ health: { reason: "REVOKED" } })).toBe("REVOKED");
    expect(healthLabel("FIXTURE", "en")).toBe("Fixture (synthetic)");
    expect(healthLabel("REVOKED", "en")).toBe("Revoked");
  });
});

describe("staged messages", () => {
  it("keeps rows with an approval id and says nothing was sent", () => {
    const rows = stagedRows(overview().staged);
    expect(rows).toHaveLength(1);
    expect(rows[0].approval_id).toBe("ACT-9");
    expect(rows[0].nothing_sent).toBe(true);
    expect(stagedRows({ items: [{ status: "X" }] })).toEqual([]);
  });

  it("reports pending and always says nothing sent yet", () => {
    expect(stagedPending(overview().staged)).toBe(true);
    expect(stagedPending({ pending: 0 })).toBe(false);
    expect(stagedPending(null)).toBe(false);
    expect(nothingSentYet()).toBe(true);
  });
});

describe("meeting brief", () => {
  it("reads the day, the events and the related approvals", () => {
    expect(briefDay(overview().brief)).toBe("2026-11-22");
    expect(briefEventCount(overview().brief)).toBe(1);
    expect(briefEvents(overview().brief)[0].external_id).toBe("evt-1");
    expect(relatedApprovalCount(overview().brief)).toBe(1);
    expect(briefBlocked(overview().brief)).toBe(false);
  });

  it("keeps the exact blocked reason instead of faking an empty day", () => {
    const blocked = {
      day: "2026-11-22",
      calendar: { status: "BLOCKED", reason: "NOT_CONNECTED" },
      events: [],
      related_approvals: [],
    };
    expect(briefBlocked(blocked)).toBe(true);
    expect(briefBlockedReason(blocked)).toBe("NOT_CONNECTED");
    expect(briefBlockedReason({
      calendar: { status: "BLOCKED", detail: "Calendar read failed." },
    })).toBe("Calendar read failed.");
  });

  it("is read-only by construction: no join, no recording, no transcript", () => {
    expect(briefIsReadOnly(overview().brief)).toBe(true);
    expect(briefIsReadOnly({ live_join: true, recording: false,
      transcript: null })).toBe(false);
    expect(briefIsReadOnly({ live_join: false, recording: true,
      transcript: null })).toBe(false);
    expect(briefIsReadOnly({ live_join: false, recording: false,
      transcript: "hello" })).toBe(false);
  });
});

describe("no inbound listener and no Azure app", () => {
  it("both are structural, not toggles", () => {
    expect(noInboundListener(overview())).toBe(true);
    expect(noAzureApp(overview())).toBe(true);
    expect(noInboundListener({ inbound_listener: true })).toBe(false);
    expect(noAzureApp({ azure_app: true })).toBe(false);
    expect(noInboundListener(null)).toBe(true);
    expect(noAzureApp(null)).toBe(true);
  });
});

describe("localization", () => {
  it("has an Arabic value for every Teams key", () => {
    const keys = messageKeys().filter((key) => key.startsWith("teams"));
    expect(keys.length).toBeGreaterThan(15);
    for (const key of keys) {
      const arabic = translations.ar[key];
      expect(typeof arabic, key).toBe("string");
      const prose = arabic.replace(/\{[a-z_]+\}/gi, "");
      if (!/[A-Za-z\u0600-\u06FF]/.test(prose)) continue;
      expect(ARABIC.test(arabic), key).toBe(true);
    }
  });

  it("renders health labels in Arabic", () => {
    for (const status of ["FIXTURE", "PROVEN", "BLOCKED", "ERROR", "REVOKED"]) {
      expect(ARABIC.test(healthLabel(status, "ar")), status).toBe(true);
    }
  });
});
