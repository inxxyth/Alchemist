// ALAN-1 Day 14 — pure connector helpers.
//
// The UI renders exactly what the API returned: a malformed row is dropped, a
// blocked inbox keeps its reason, and a connected account is only one whose
// account status is ACTIVE.  No helper connects, revokes or sends.

import { describe, expect, it } from "vitest";
import {
  connectorDetail,
  connectorName,
  connectorRows,
  connectorStatusLabel,
  connectorTone,
  healthRows,
  inboxBlocked,
  inboxCountLabel,
  inboxItems,
  isConnected,
  type ConnectorHealthResponse,
  type ConnectorReadResponse,
} from "./connectors";

const ARABIC = /[\u0600-\u06FF]/;

function health(): ConnectorHealthResponse {
  return {
    status: "OK",
    school_id: "default",
    as_of: "2026-11-20T00:00:00+04:00",
    connectors: [
      {
        connector: "gmail",
        status: "FIXTURE",
        scopes: ["gmail.readonly", "gmail.compose"],
        detail: "Synthetic fixture in use.",
        account: {
          connector: "gmail",
          status: "ACTIVE",
          scopes: ["gmail.readonly"],
          token_ref: "composio:session",
        },
      },
      {
        connector: "calendar",
        status: "BLOCKED",
        reason: "NOT_CONNECTED",
        detail: "Connect Google Calendar for this staff member.",
        scopes: ["calendar.readonly"],
        account: null,
      },
    ],
    alan_can_write: false,
  };
}

function inbox(): ConnectorReadResponse {
  return {
    status: "OK",
    school_id: "default",
    connector: "gmail",
    source: "fixture",
    as_of: "2026-11-20T00:00:00+04:00",
    row_count: 2,
    pii_redactions: 1,
    items: [
      {
        external_id: "msg-1",
        summary: "Synthetic parent query",
        occurred_at: "2026-11-19T08:00:00+04:00",
        labels: ["inbox"],
        pii_scrubbed: true,
      },
      {
        external_id: "msg-2",
        summary: "Synthetic staff note",
        occurred_at: "2026-11-19T09:00:00+04:00",
        labels: ["staff"],
        pii_scrubbed: true,
      },
    ],
    alan_can_write: false,
  };
}

describe("connector health rows", () => {
  it("keeps well-formed rows and drops a row without a connector or status", () => {
    const rows = connectorRows(health());
    expect(rows.map((row) => row.connector)).toEqual(["gmail", "calendar"]);
    expect(
      healthRows([
        { connector: "gmail", status: "FIXTURE" },
        { connector: "", status: "BLOCKED" },
        { connector: "calendar" },
        null,
      ]),
    ).toHaveLength(1);
    expect(healthRows(null)).toEqual([]);
    expect(connectorRows(null)).toEqual([]);
  });

  it("maps statuses to the reserved tones", () => {
    expect(connectorTone("PROVEN")).toBe("good");
    expect(connectorTone("FIXTURE")).toBe("neutral");
    expect(connectorTone("BLOCKED")).toBe("warning");
    expect(connectorTone("REVOKED")).toBe("warning");
    expect(connectorTone("ERROR")).toBe("critical");
    expect(connectorTone("unexpected")).toBe("neutral");
  });

  it("labels statuses in English and Arabic", () => {
    expect(connectorStatusLabel("FIXTURE", "en")).toBe("Fixture (synthetic)");
    expect(connectorStatusLabel("BLOCKED", "en")).toBe("Blocked");
    expect(connectorStatusLabel("PROVEN", "en")).toBe("Proven");
    expect(connectorStatusLabel("REVOKED", "ar")).toMatch(ARABIC);
    expect(connectorStatusLabel("ERROR", "ar")).toMatch(ARABIC);
  });

  it("names the two Day 14 connectors without translating their product names", () => {
    const rows = connectorRows(health());
    expect(connectorName(rows[0], "en")).toBe("Gmail");
    expect(connectorName(rows[1], "en")).toBe("Google Calendar");
    expect(connectorName(rows[1], "ar")).toMatch(ARABIC);
  });

  it("treats only an ACTIVE account as connected", () => {
    const rows = connectorRows(health());
    expect(isConnected(rows[0])).toBe(true);
    expect(isConnected(rows[1])).toBe(false);
    expect(
      isConnected({
        connector: "gmail",
        status: "BLOCKED",
        account: { connector: "gmail", status: "REVOKED", scopes: [] },
      }),
    ).toBe(false);
  });

  it("shows the exact detail before the note or env name", () => {
    expect(
      connectorDetail({
        connector: "gmail",
        status: "BLOCKED",
        detail: "exact input",
        note: "generic note",
        env: "COMPOSIO_API_KEY",
      }),
    ).toBe("exact input");
    expect(
      connectorDetail({ connector: "gmail", status: "BLOCKED", env: "COMPOSIO_API_KEY" }),
    ).toBe("COMPOSIO_API_KEY");
  });
});

describe("connector inbox", () => {
  it("returns items only for a successful read", () => {
    expect(inboxItems(inbox()).map((item) => item.external_id)).toEqual([
      "msg-1",
      "msg-2",
    ]);
    expect(inboxBlocked(inbox())).toBe(false);
    expect(inboxBlocked({ ...inbox(), status: "BLOCKED" })).toBe(true);
    expect(inboxBlocked(null)).toBe(true);
    expect(inboxItems({ ...inbox(), status: "BLOCKED" })).toEqual([]);
  });

  it("drops a malformed item instead of rendering a blank card", () => {
    const items = inboxItems({
      ...inbox(),
      items: [
        { external_id: "ok", summary: "Kept", occurred_at: "", labels: [], pii_scrubbed: true },
        { external_id: "", summary: "No id", occurred_at: "", labels: [], pii_scrubbed: true },
        { external_id: "no-summary", summary: "", occurred_at: "", labels: [], pii_scrubbed: true },
      ],
    });
    expect(items.map((item) => item.external_id)).toEqual(["ok"]);
  });

  it("localizes the message count", () => {
    expect(inboxCountLabel(2, "en")).toBe("2 messages");
    expect(inboxCountLabel(2, "ar")).toMatch(ARABIC);
    expect(inboxCountLabel(2, "ar")).toContain("2");
  });
});
