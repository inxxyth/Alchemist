// ALAN-1 Day 15 — WhatsApp card helpers.
//
// Node-env tests, no DOM.  They pin the contract the card relies on: only rows
// that can be described are rendered, a missing receipt count is a real zero,
// a missing as-of is "not fresh", the blocked reasons keep their exact code,
// and every new string exists in both English and Arabic.

import { describe, expect, it } from "vitest";
import { messageKeys, translations } from "./branding";
import {
  RECEIPT_STATUSES,
  blockerLabels,
  draftApprovalId,
  draftPending,
  draftTemplate,
  inboundEmpty,
  inboundIntents,
  inboundLatest,
  inboundTotal,
  nothingSentYet,
  previewBlockers,
  previewConsentGranted,
  previewCurfewAllowed,
  previewRecipient,
  previewSendable,
  previewTemplate,
  receiptAsOf,
  receiptCount,
  receiptEmpty,
  receiptFresh,
  receiptLabel,
  receiptRows,
  receiptText,
  receiptTone,
  receiptTotal,
  transportReady,
  type WhatsAppOverview,
} from "./whatsapp";

const ARABIC = /[\u0600-\u06FF]/;

function overview(overrides: Partial<WhatsAppOverview> = {}): WhatsAppOverview {
  return {
    status: "OK",
    as_of: "2026-11-21T08:00:00+00:00",
    transport: { configured: true, detail: "Cloud API configured." },
    inbound: {
      status: "OK",
      total: 2,
      by_intent: [
        { intent: "ABSENCE_NOTICE", count: 2 },
        { intent: "GENERAL_QUERY", count: 1 },
      ],
      latest: [
        {
          external_id: "wamid.A",
          intent: "ABSENCE_NOTICE",
          summary: "Absent today, phone [redacted]",
          received_at: "2026-11-21T07:00:00+00:00",
          pii_scrubbed: true,
        },
      ],
    },
    draft: {
      count: 1,
      nothing_sent: true,
      latest: {
        approval_id: "ACT-1",
        template: "attendance_day1notice_v1",
        stage: "DAY_1_NOTICE",
        language: "en",
        created_at: "2026-11-21T07:30:00+00:00",
      },
    },
    receipts: {
      status: "OK",
      counts: { SENT: 1, DELIVERED: 2, READ: 3, FAILED: 1 },
      total: 7,
      last_receipt_as_of: "2026-11-21T07:45:00+00:00",
    },
    official_api_only: true,
    alan_can_write: false,
    ...overrides,
  };
}

describe("inbound rows", () => {
  it("keeps only intents with a name and a finite non-negative count", () => {
    const rows = inboundIntents({
      by_intent: [
        { intent: "ABSENCE_NOTICE", count: 2 },
        { intent: "", count: 5 },
        { intent: "BROKEN", count: -1 },
        { intent: "MISSING" },
        null,
        "nope",
      ],
    });
    expect(rows).toEqual([{ intent: "ABSENCE_NOTICE", count: 2 }]);
  });

  it("returns an empty list for a missing or malformed summary", () => {
    expect(inboundIntents(null)).toEqual([]);
    expect(inboundIntents({ by_intent: "nope" })).toEqual([]);
    expect(inboundIntents(undefined)).toEqual([]);
  });

  it("counts the total and reports empty honestly", () => {
    expect(inboundTotal(overview().inbound)).toBe(2);
    expect(inboundEmpty(overview().inbound)).toBe(false);
    expect(inboundTotal({ total: 0 })).toBe(0);
    expect(inboundEmpty(null)).toBe(true);
  });

  it("keeps only previews with an id and marks scrubbing", () => {
    const rows = inboundLatest({
      latest: [
        { external_id: "wamid.A", intent: "X", summary: "s",
          received_at: "2026-11-21T07:00:00+00:00", pii_scrubbed: true },
        { summary: "no id" },
        { external_id: "wamid.B" },
      ],
    });
    expect(rows.map((row) => row.external_id)).toEqual(["wamid.A", "wamid.B"]);
    expect(rows[0].pii_scrubbed).toBe(true);
    expect(rows[1].pii_scrubbed).toBe(false);
    expect(rows[1].summary).toBe("");
  });

  it("never surfaces a phone or an address from a stored preview", () => {
    const rows = inboundLatest(overview().inbound);
    const serialized = JSON.stringify(rows);
    expect(serialized).not.toContain("+971");
    expect(serialized).not.toContain("@");
  });
});

describe("receipts", () => {
  it("always renders the four ledger statuses in order", () => {
    expect(RECEIPT_STATUSES).toEqual(["SENT", "DELIVERED", "READ", "FAILED"]);
    expect(receiptRows(overview().receipts)).toEqual([
      { status: "SENT", count: 1 },
      { status: "DELIVERED", count: 2 },
      { status: "READ", count: 3 },
      { status: "FAILED", count: 1 },
    ]);
  });

  it("renders a missing status as a real zero, never as absent", () => {
    const rows = receiptRows({ counts: { SENT: 4 } });
    expect(rows).toEqual([
      { status: "SENT", count: 4 },
      { status: "DELIVERED", count: 0 },
      { status: "READ", count: 0 },
      { status: "FAILED", count: 0 },
    ]);
    expect(receiptRows(null).every((row) => row.count === 0)).toBe(true);
  });

  it("maps a status to its label and tone", () => {
    expect(receiptLabel("READ", "en")).toContain("Read");
    expect(receiptLabel("DELIVERED", "en")).toContain("Delivered");    expect(receiptLabel("SENT", "en")).toContain("Sent");
    expect(receiptLabel("FAILED", "en")).toContain("Failed");
    expect(receiptTone("READ")).toBe("good");
    expect(receiptTone("DELIVERED")).toBe("good");
    expect(receiptTone("FAILED")).toBe("critical");
    expect(receiptTone("SENT")).toBe("neutral");
    expect(receiptTone("SOMETHING_ELSE")).toBe("neutral");
  });

  it("interpolates the count instead of rendering a literal placeholder", () => {
    expect(receiptText("READ", 3, "en")).toBe("Read 3");
    expect(receiptText("FAILED", 0, "en")).toBe("Failed 0");
    expect(receiptText("SENT", 2, "en")).not.toContain("{count}");
    expect(receiptText("READ", 3, "ar")).not.toContain("{count}");
    expect(ARABIC.test(receiptText("READ", 3, "ar"))).toBe(true);
  });

  it("counts a single status, the total, and empty", () => {
    expect(receiptCount(overview().receipts, "READ")).toBe(3);
    expect(receiptCount(overview().receipts, "read")).toBe(3);
    expect(receiptCount(overview().receipts, "UNKNOWN")).toBe(0);
    expect(receiptTotal(overview().receipts)).toBe(7);
    expect(receiptEmpty({ counts: {}, total: 0 })).toBe(true);
    // A non-receipt ledger state is still part of the total.
    expect(receiptTotal({ counts: { SENT: 1 }, other: { STAGED: 2 },
      total: 3 })).toBe(3);
  });

  it("treats a missing as-of as not fresh", () => {
    expect(receiptAsOf(overview().receipts)).toBe(
      "2026-11-21T07:45:00+00:00",
    );
    expect(receiptFresh(overview().receipts)).toBe(true);
    expect(receiptAsOf({ counts: {}, last_receipt_as_of: null })).toBeNull();
    expect(receiptFresh({ counts: {}, last_receipt_as_of: null })).toBe(false);
  });
});

describe("draft state", () => {
  it("reports a pending approval without a student name", () => {
    const draft = overview().draft;
    expect(draftPending(draft)).toBe(true);
    expect(draftTemplate(draft)).toBe("attendance_day1notice_v1");
    expect(draftApprovalId(draft)).toBe("ACT-1");
    expect(JSON.stringify(draft)).not.toContain("Omar");
  });

  it("reports an empty queue as not pending", () => {
    expect(draftPending({ count: 0, nothing_sent: true, latest: null }))
      .toBe(false);
    expect(draftPending(null)).toBe(false);
    expect(draftTemplate(null)).toBe("");
    expect(draftApprovalId(undefined)).toBe("");
  });

  it("always says nothing sent yet", () => {
    expect(nothingSentYet()).toBe(true);
  });
});

describe("transport and blocked states", () => {
  it("reads the Cloud API readiness flag", () => {
    expect(transportReady(overview())).toBe(true);
    expect(transportReady({ transport: { configured: false } })).toBe(false);
    expect(transportReady(null)).toBe(false);
  });

  it("names the exact blocker instead of a generic failure", () => {
    expect(blockerLabels(["CONSENT_MISSING"], "en")).toEqual([
      "Missing consent",
    ]);
    expect(blockerLabels(["CURFEW_ACTIVE"], "en")).toEqual([
      "Held by curfew",
    ]);
    expect(blockerLabels(["TRANSPORT_NOT_CONFIGURED"], "en")).toEqual([
      "Missing Cloud API credentials",
    ]);
    // An unmapped code keeps its code: never a guessed reason.
    expect(blockerLabels(["SOMETHING_NEW"], "en")).toEqual(["SOMETHING_NEW"]);
    expect(blockerLabels(null, "en")).toEqual([]);
  });
});

describe("template preview", () => {
  const preview = {
    status: "PREVIEW",
    template: {
      name: "attendance_day1notice_v1",
      language: "en",
      variables: ["Synthetic Student", "6", "1.0", "2026-09-14"],
    },
    recipient: { present: true, masked: "\u2022\u2022\u2022\u2022233" },
    consent: { granted: true, status: "GRANTED" },
    curfew: { allowed_now: true, release_at_utc: null },
    sendable: true,
    blockers: [],
  };

  it("reads the template name, language and variables", () => {
    const template = previewTemplate(preview);
    expect(template?.name).toBe("attendance_day1notice_v1");
    expect(template?.language).toBe("en");
    expect(template?.variables).toHaveLength(4);
    expect(previewTemplate({ template: {} })).toBeNull();
  });

  it("never exposes an unmasked recipient", () => {
    const recipient = previewRecipient(preview);
    expect(recipient?.present).toBe(true);
    expect(recipient?.masked.startsWith("\u2022")).toBe(true);
    expect(recipient?.masked).not.toContain("+971");
  });

  it("reads consent, curfew and sendability", () => {
    expect(previewConsentGranted(preview)).toBe(true);
    expect(previewCurfewAllowed(preview)).toBe(true);
    expect(previewSendable(preview)).toBe(true);
    expect(previewBlockers(preview, "en")).toEqual([]);

    const blocked = {
      ...preview,
      consent: { granted: false, status: "MISSING" },
      sendable: false,
      blockers: ["CONSENT_MISSING", "CURFEW_ACTIVE"],
    };
    expect(previewConsentGranted(blocked)).toBe(false);
    expect(previewSendable(blocked)).toBe(false);
    expect(previewBlockers(blocked, "en")).toEqual([
      "Missing consent",
      "Held by curfew",
    ]);
  });
});

describe("localization", () => {
  it("has an Arabic value for every WhatsApp key", () => {
    const keys = messageKeys().filter((key) => key.startsWith("whatsapp"));
    expect(keys.length).toBeGreaterThan(30);
    for (const key of keys) {
      const arabic = translations.ar[key];
      expect(typeof arabic, key).toBe("string");
      // A pure format string ("{intent} · {count}") carries no prose to
      // translate; everything with words must be Arabic.
      const prose = arabic.replace(/\{[a-z_]+\}/gi, "");
      if (!/[A-Za-z\u0600-\u06FF]/.test(prose)) continue;
      expect(ARABIC.test(arabic), key).toBe(true);
    }
  });

  it("renders the blocked reasons in Arabic", () => {
    expect(blockerLabels(["CONSENT_MISSING"], "ar")).toEqual([
      "الموافقة مفقودة",
    ]);
    expect(blockerLabels(["CURFEW_ACTIVE"], "ar")).toEqual([
      "محتجز بحظر الوقت",
    ]);
  });

  it("renders receipt labels in Arabic", () => {
    for (const status of RECEIPT_STATUSES) {
      const label = receiptLabel(status, "ar");
      expect(ARABIC.test(label), status).toBe(true);
    }
  });
});
