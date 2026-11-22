// Pure helpers for the Day 16 Teams cards.
//
// The API returns channel names, scrubbed messages, staged approvals and a
// calendar brief.  This module never trusts a row it cannot describe: a
// malformed channel or staged item is dropped rather than shown with a guessed
// value, and a brief that could not read the calendar keeps its exact blocked
// reason instead of pretending there are no meetings.
//
// There is no send helper here.  The cards are read surfaces; staging is a POST
// and sending stays behind the approval API.

import type { Tone } from "../api/types";
import { translate, type Locale, type MessageKey } from "./branding";

export interface TeamsChannel {
  channel_id: string;
  name: string;
  description: string;
  members: number;
}

export interface TeamsMessage {
  external_id: string;
  summary: string;
  occurred_at: string;
  labels: string[];
  pii_scrubbed: boolean;
}

export interface TeamsChannelsResponse {
  status: string;
  count: number;
  channels: TeamsChannel[];
  source?: string;
  as_of?: string;
}

export interface TeamsMessagesResponse {
  status: string;
  count: number;
  channel_id: string;
  items: TeamsMessage[];
  source?: string;
  as_of?: string;
}

export interface TeamsStagedItem {
  approval_id: string;
  status: string;
  channel_name: string;
  body_preview: string;
  created_at: string | null;
  nothing_sent: boolean;
}

export interface TeamsStaged {
  status: string;
  count: number;
  pending: number;
  items: TeamsStagedItem[];
}

export interface TeamsHealth {
  connector: string;
  label?: string;
  status: string;
  reason?: string;
  detail?: string;
  source?: string;
}

export interface TeamsBriefEvent {
  external_id: string;
  summary: string;
  occurred_at: string;
  labels: string[];
}

export interface TeamsBrief {
  status: string;
  day: string;
  calendar: { status: string; reason?: string; detail?: string };
  events: TeamsBriefEvent[];
  event_count: number;
  related_approvals: { approval_id: string; action: string }[];
  live_join: boolean;
  recording: boolean;
  transcript: null;
  as_of?: string;
}

export interface TeamsOverview {
  status: string;
  as_of?: string;
  health?: TeamsHealth;
  staged?: TeamsStaged;
  brief?: TeamsBrief;
  inbound_listener?: boolean;
  azure_app?: boolean;
  alan_can_write?: boolean;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function count(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    return 0;
  }
  return Math.trunc(value);
}

function record(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

export function channelRows(value: unknown): TeamsChannel[] {
  const body = record(value);
  if (!body || !Array.isArray(body.channels)) return [];
  return body.channels
    .map((item): TeamsChannel | null => {
      const row = record(item);
      if (!row) return null;
      const channel_id = text(row.channel_id);
      if (!channel_id) return null;
      return {
        channel_id,
        name: text(row.name) || channel_id,
        description: text(row.description),
        members: count(row.members),
      };
    })
    .filter((row): row is TeamsChannel => row !== null);
}

export function messageRows(value: unknown): TeamsMessage[] {
  const body = record(value);
  if (!body || !Array.isArray(body.items)) return [];
  return body.items
    .map((item): TeamsMessage | null => {
      const row = record(item);
      if (!row) return null;
      const external_id = text(row.external_id);
      if (!external_id) return null;
      return {
        external_id,
        summary: text(row.summary),
        occurred_at: text(row.occurred_at),
        labels: Array.isArray(row.labels)
          ? row.labels.filter((l): l is string => typeof l === "string")
          : [],
        pii_scrubbed: row.pii_scrubbed === true,
      };
    })
    .filter((row): row is TeamsMessage => row !== null);
}

export function healthStatus(value: unknown): string {
  const overview = record(value);
  const health = record(overview?.health);
  return text(health?.status) || "BLOCKED";
}

export function healthDetail(value: unknown): string {
  const overview = record(value);
  const health = record(overview?.health);
  const detail = text(health?.detail);
  if (detail) return detail;
  const reason = text(health?.reason);
  if (reason === "NOT_CONNECTED") {
    return "Connect Microsoft Teams for this staff member.";
  }
  return reason;
}

export function healthTone(status: string): Tone {
  switch (text(status).toUpperCase()) {
    case "PROVEN":
    case "ACTIVE":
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
  PROVEN: "connectorStatusProven",
  FIXTURE: "connectorStatusFixture",
  BLOCKED: "connectorStatusBlocked",
  ERROR: "connectorStatusError",
  ACTIVE: "connectorStatusConnected",
  REVOKED: "connectorStatusRevoked",
};

export function healthLabel(status: string, locale: Locale = "en"): string {
  const key = STATUS_KEYS[text(status).toUpperCase()];
  return key ? translate(locale, key) : text(status) || translate(locale, "connectorStatusBlocked");
}

export function stagedRows(value: unknown): TeamsStagedItem[] {
  const body = record(value);
  if (!body || !Array.isArray(body.items)) return [];
  return body.items
    .map((item): TeamsStagedItem | null => {
      const row = record(item);
      if (!row) return null;
      const approval_id = text(row.approval_id);
      if (!approval_id) return null;
      return {
        approval_id,
        status: text(row.status),
        channel_name: text(row.channel_name),
        body_preview: text(row.body_preview),
        created_at: text(row.created_at) || null,
        nothing_sent: row.nothing_sent !== false,
      };
    })
    .filter((row): row is TeamsStagedItem => row !== null);
}

export function stagedPending(value: unknown): boolean {
  const body = record(value);
  return count(body?.pending) > 0;
}

/** Nothing is ever sent by Alan's cards, whatever the queue says. */
export function nothingSentYet(): boolean {
  return true;
}

export function briefEvents(value: unknown): TeamsBriefEvent[] {
  const brief = record(value);
  if (!brief || !Array.isArray(brief.events)) return [];
  return brief.events
    .map((item): TeamsBriefEvent | null => {
      const row = record(item);
      if (!row) return null;
      const external_id = text(row.external_id);
      if (!external_id) return null;
      return {
        external_id,
        summary: text(row.summary),
        occurred_at: text(row.occurred_at),
        labels: Array.isArray(row.labels)
          ? row.labels.filter((l): l is string => typeof l === "string")
          : [],
      };
    })
    .filter((row): row is TeamsBriefEvent => row !== null);
}

export function briefBlocked(value: unknown): boolean {
  const brief = record(value);
  const calendar = record(brief?.calendar);
  return text(calendar?.status) !== "OK";
}

export function briefBlockedReason(value: unknown): string {
  const brief = record(value);
  const calendar = record(brief?.calendar);
  const detail = text(calendar?.detail);
  if (detail) return detail;
  return text(calendar?.reason) || "NOT_CONNECTED";
}

export function briefEventCount(value: unknown): number {
  return briefEvents(value).length;
}

export function briefDay(value: unknown): string {
  const brief = record(value);
  return text(brief?.day);
}

export function relatedApprovalCount(value: unknown): number {
  const brief = record(value);
  return Array.isArray(brief?.related_approvals)
    ? brief.related_approvals.length
    : 0;
}

/** The brief never joins, records or transcribes. */
export function briefIsReadOnly(value: unknown): boolean {
  const brief = record(value);
  if (!brief) return true;
  return brief.live_join === false
    && brief.recording === false
    && (brief.transcript === null || brief.transcript === undefined);
}

/** No inbound listener and no Azure app: both are structural, not toggles. */
export function noInboundListener(value: unknown): boolean {
  const overview = record(value);
  return overview?.inbound_listener !== true;
}

export function noAzureApp(value: unknown): boolean {
  const overview = record(value);
  return overview?.azure_app !== true;
}
