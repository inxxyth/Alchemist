// Pure helpers for the Day 14 per-person connector surface.
//
// The API returns one row per connector for the authenticated person.  A
// malformed row is dropped rather than rendered with a guessed status, and a
// blocked read keeps its exact reason (NOT_CONNECTED, REVOKED, ...).  Nothing
// here connects, revokes, sends or approves: the settings page calls the typed
// client.

import type { Tone } from "../api/types";
import { translate, type Locale, type MessageKey } from "./branding";

export interface ConnectorAccount {
  connector: string;
  status: string;
  scopes: string[];
  account_ref?: string;
  token_ref?: string;
  last_sync_at?: string | null;
  created_at?: string | null;
}

export interface ConnectorHealthRow {
  connector: string;
  label?: string;
  status: string;
  reason?: string;
  detail?: string;
  note?: string;
  env?: string;
  source?: string;
  scopes?: string[];
  account?: ConnectorAccount | null;
  provider?: string;
  tool_count?: number;
  has_read_tool?: boolean;
  has_draft_tool?: boolean;
}

export interface ConnectorHealthResponse {
  status: string;
  school_id: string;
  as_of: string;
  connectors: ConnectorHealthRow[];
  alan_can_write?: boolean;
}

export interface ConnectorItem {
  external_id: string;
  summary: string;
  occurred_at: string;
  labels: string[];
  pii_scrubbed: boolean;
}

export interface ConnectorReadResponse {
  status: string;
  school_id: string;
  connector: string;
  reason?: string;
  detail?: string;
  source?: string | null;
  as_of: string;
  row_count: number;
  pii_redactions?: number;
  items: ConnectorItem[];
  evidence?: Record<string, unknown>;
  alan_can_write?: boolean;
}

export const DAY14_CONNECTORS = ["gmail", "calendar"] as const;

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is string => typeof item === "string" && item.trim() !== "",
  );
}

function accountOf(value: unknown): ConnectorAccount | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Record<string, unknown>;
  const connector = text(row.connector);
  const status = text(row.status);
  if (!connector || !status) return null;
  return {
    connector,
    status,
    scopes: stringList(row.scopes),
    account_ref: text(row.account_ref) || undefined,
    token_ref: text(row.token_ref) || undefined,
    last_sync_at:
      typeof row.last_sync_at === "string" ? row.last_sync_at : null,
    created_at:
      typeof row.created_at === "string" ? row.created_at : null,
  };
}

/** Keep only rows the UI can describe without inventing a status. */
export function healthRows(value: unknown): ConnectorHealthRow[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item): ConnectorHealthRow | null => {
      if (!item || typeof item !== "object") return null;
      const row = item as Record<string, unknown>;
      const connector = text(row.connector);
      const status = text(row.status);
      if (!connector || !status) return null;
      return {
        connector,
        label: text(row.label) || undefined,
        status,
        reason: text(row.reason) || undefined,
        detail: text(row.detail) || undefined,
        note: text(row.note) || undefined,
        env: text(row.env) || undefined,
        source: text(row.source) || undefined,
        scopes: stringList(row.scopes),
        account: accountOf(row.account),
        provider: text(row.provider) || undefined,
        tool_count:
          typeof row.tool_count === "number" ? row.tool_count : undefined,
        has_read_tool: row.has_read_tool === true,
        has_draft_tool: row.has_draft_tool === true,
      };
    })
    .filter((row): row is ConnectorHealthRow => row !== null);
}

export function connectorRows(
  data: ConnectorHealthResponse | null | undefined,
): ConnectorHealthRow[] {
  return healthRows(data?.connectors);
}

export function connectorName(
  row: ConnectorHealthRow,
  locale: Locale = "en",
): string {
  if (row.connector === "gmail") return translate(locale, "connectorGmail");
  if (row.connector === "calendar") return translate(locale, "connectorCalendar");
  return row.label || row.connector;
}

export function connectorTone(status: string): Tone {
  switch (text(status).toUpperCase()) {
    case "PROVEN":
      return "good";
    case "FIXTURE":
      return "neutral";
    case "BLOCKED":
    case "REVOKED":
      return "warning";
    case "ERROR":
      return "critical";
    default:
      return "neutral";
  }
}

const STATUS_KEYS: Record<string, MessageKey> = {
  FIXTURE: "connectorStatusFixture",
  PROVEN: "connectorStatusProven",
  BLOCKED: "connectorStatusBlocked",
  ERROR: "connectorStatusError",
  ACTIVE: "connectorStatusConnected",
  CONNECTED: "connectorStatusConnected",
  REVOKED: "connectorStatusRevoked",
};

export function connectorStatusLabel(
  status: string,
  locale: Locale = "en",
): string {
  const key = STATUS_KEYS[text(status).toUpperCase()];
  return key ? translate(locale, key) : text(status) || translate(locale, "connectorStatusBlocked");
}

export function isConnected(row: ConnectorHealthRow): boolean {
  return row.account?.status?.toUpperCase() === "ACTIVE";
}

export function connectorDetail(row: ConnectorHealthRow): string {
  return row.detail || row.note || row.env || "";
}

export function inboxItems(
  data: ConnectorReadResponse | null | undefined,
): ConnectorItem[] {
  if (!data || data.status !== "OK" || !Array.isArray(data.items)) return [];
  return data.items.filter((item): item is ConnectorItem => {
    if (!item || typeof item !== "object") return false;
    return (
      typeof item.external_id === "string" &&
      item.external_id.trim() !== "" &&
      typeof item.summary === "string" &&
      item.summary.trim() !== ""
    );
  });
}

export function inboxBlocked(
  data: ConnectorReadResponse | null | undefined,
): boolean {
  return !data || data.status !== "OK";
}

export function inboxReason(
  data: ConnectorReadResponse | null | undefined,
): string {
  return text(data?.reason);
}

export function inboxDetail(
  data: ConnectorReadResponse | null | undefined,
): string {
  return text(data?.detail);
}

export function inboxCountLabel(
  count: number,
  locale: Locale = "en",
): string {
  return translate(locale, "connectorInboxMessages", { count });
}

export const CONNECTOR_SOURCE_LABEL: Record<string, string> = {
  fixture: "fixture",
  composio: "composio",
};
