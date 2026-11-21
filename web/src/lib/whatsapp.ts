// Pure helpers for the Day 15 WhatsApp Business card.
//
// The API returns counts and scrubbed summaries.  This module never trusts a
// row it cannot describe: a malformed intent row is dropped rather than shown
// with a guessed count, a missing receipt count renders as zero (the API
// returns every status explicitly), and an absent `last_receipt_as_of` is
// surfaced as "not fresh" rather than smoothed over.
//
// There is no send, draft, approve or submit helper here.  The card is a read
// surface; staging and sending stay on the attendance page and the approval
// API.

import type { Tone } from "../api/types";
import { translate, type Locale, type MessageKey } from "./branding";

export interface WhatsAppInboundIntent {
  intent: string;
  count: number;
}

export interface WhatsAppInboundItem {
  external_id: string;
  intent: string;
  summary: string;
  received_at: string | null;
  pii_scrubbed: boolean;
}

export interface WhatsAppInboundSummary {
  status: string;
  total: number;
  by_intent: WhatsAppInboundIntent[];
  latest: WhatsAppInboundItem[];
}

export interface WhatsAppReceiptRow {
  status: string;
  count: number;
}

export interface WhatsAppReceiptSummary {
  status: string;
  counts: Record<string, number>;
  total: number;
  last_receipt_as_of: string | null;
}

export interface WhatsAppDraftLatest {
  approval_id: string;
  template: string;
  stage: string;
  language: string;
  created_at: string | null;
}

export interface WhatsAppDraft {
  count: number;
  nothing_sent: boolean;
  latest: WhatsAppDraftLatest | null;
}

export interface WhatsAppTransport {
  configured: boolean;
  detail?: string;
  missing?: string[];
}

export interface WhatsAppOverview {
  status: string;
  as_of?: string;
  connector?: string;
  transport?: WhatsAppTransport;
  inbound?: WhatsAppInboundSummary;
  draft?: WhatsAppDraft;
  receipts?: WhatsAppReceiptSummary;
  official_api_only?: boolean;
  alan_can_write?: boolean;
}

export interface WhatsAppTemplate {
  name: string;
  language: string;
  variables: string[];
}

export interface WhatsAppRecipient {
  present: boolean;
  masked: string;
}

export interface WhatsAppConsent {
  granted: boolean;
  status: string;
}

export interface WhatsAppCurfew {
  allowed_now: boolean;
  release_at_utc: string | null;
}

export interface WhatsAppPreview {
  status: string;
  template?: WhatsAppTemplate;
  recipient?: WhatsAppRecipient;
  consent?: WhatsAppConsent;
  curfew?: WhatsAppCurfew;
  direction?: string;
  sendable?: boolean;
  blockers?: string[];
}

/** The ledger states the receipt card reports, in ledger order. */
export const RECEIPT_STATUSES = ["SENT", "DELIVERED", "READ", "FAILED"] as const;

const RECEIPT_KEYS: Record<string, MessageKey> = {
  SENT: "whatsappReceiptSent",
  DELIVERED: "whatsappReceiptDelivered",
  READ: "whatsappReceiptRead",
  FAILED: "whatsappReceiptFailed",
};

const BLOCKER_KEYS: Record<string, MessageKey> = {
  CONSENT_MISSING: "whatsappBlockedConsent",
  CURFEW_ACTIVE: "whatsappBlockedCurfew",
  TRANSPORT_NOT_CONFIGURED: "whatsappBlockedTransport",
};

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function count(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  if (value < 0) return null;
  return Math.trunc(value);
}

function record(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  return value as Record<string, unknown>;
}

/** Keep only intent rows the card can render without inventing a count. */
export function inboundIntents(value: unknown): WhatsAppInboundIntent[] {
  const summary = record(value);
  if (!summary || !Array.isArray(summary.by_intent)) return [];
  return summary.by_intent
    .map((item): WhatsAppInboundIntent | null => {
      const row = record(item);
      if (!row) return null;
      const intent = text(row.intent);
      const total = count(row.count);
      if (!intent || total === null) return null;
      return { intent, count: total };
    })
    .filter((row): row is WhatsAppInboundIntent => row !== null);
}

export function inboundTotal(value: unknown): number {
  const summary = record(value);
  if (!summary) return 0;
  return count(summary.total) ?? 0;
}

/** Keep only inbound previews that carry an id and a scrubbed summary. */
export function inboundLatest(value: unknown): WhatsAppInboundItem[] {
  const summary = record(value);
  if (!summary || !Array.isArray(summary.latest)) return [];
  return summary.latest
    .map((item): WhatsAppInboundItem | null => {
      const row = record(item);
      if (!row) return null;
      const external_id = text(row.external_id);
      if (!external_id) return null;
      return {
        external_id,
        intent: text(row.intent),
        summary: text(row.summary),
        received_at: text(row.received_at) || null,
        pii_scrubbed: row.pii_scrubbed === true,
      };
    })
    .filter((row): row is WhatsAppInboundItem => row !== null);
}

export function inboundEmpty(value: unknown): boolean {
  return inboundTotal(value) === 0;
}

/** Always four rows, in ledger order; a missing status is a real zero. */
export function receiptRows(value: unknown): WhatsAppReceiptRow[] {
  const summary = record(value);
  const counts = record(summary?.counts) ?? {};
  return RECEIPT_STATUSES.map((status) => ({
    status,
    count: count(counts[status]) ?? 0,
  }));
}

export function receiptCount(value: unknown, status: string): number {
  const row = receiptRows(value).find(
    (entry) => entry.status === status.toUpperCase(),
  );
  return row?.count ?? 0;
}

export function receiptTotal(value: unknown): number {
  const summary = record(value);
  const rows = receiptRows(value);
  const summed = rows.reduce((sum, row) => sum + row.count, 0);
  // A non-zero `other` bucket means the ledger holds states the card does not
  // show; the total must still match the rows, so it is reported as-is.
  const other = record(summary?.other) ?? {};
  const extra = Object.values(other).reduce<number>(
    (sum, entry) => sum + (count(entry) ?? 0),
    0,
  );
  return count(summary?.total) ?? summed + extra;
}

export function receiptEmpty(value: unknown): boolean {
  return receiptTotal(value) === 0;
}

/** A missing as-of is not fresh; the caller must not label the count current. */
export function receiptAsOf(value: unknown): string | null {
  const summary = record(value);
  return text(summary?.last_receipt_as_of) || null;
}

export function receiptFresh(value: unknown): boolean {
  return receiptAsOf(value) !== null;
}

export function receiptLabel(
  status: string,
  locale: Locale = "en",
): string {
  const key = RECEIPT_KEYS[text(status).toUpperCase()];
  return key ? translate(locale, key) : text(status);
}

/** A receipt label with its count interpolated — never a literal `{count}`. */
export function receiptText(
  status: string,
  value: number,
  locale: Locale = "en",
): string {
  const key = RECEIPT_KEYS[text(status).toUpperCase()];
  if (!key) return `${text(status)} ${value}`;
  return translate(locale, key, { count: value });
}

export function receiptTone(status: string): Tone {
  switch (text(status).toUpperCase()) {
    case "READ":
    case "DELIVERED":
      return "good";
    case "SENT":
      return "neutral";
    case "FAILED":
      return "critical";
    default:
      return "neutral";
  }
}

export function draftPending(value: unknown): boolean {
  const draft = record(value);
  return (count(draft?.count) ?? 0) > 0;
}

export function draftTemplate(value: unknown): string {
  const draft = record(value);
  const latest = record(draft?.latest);
  return text(latest?.template);
}

export function draftApprovalId(value: unknown): string {
  const draft = record(value);
  const latest = record(draft?.latest);
  return text(latest?.approval_id);
}

/** The card's own copy: nothing is ever sent by Alan, whatever the state. */
export function nothingSentYet(): boolean {
  return true;
}

export function transportReady(value: unknown): boolean {
  const overview = record(value);
  const transport = record(overview?.transport);
  return transport?.configured === true;
}

export function blockerLabels(
  codes: unknown,
  locale: Locale = "en",
): string[] {
  if (!Array.isArray(codes)) return [];
  return codes
    .map((code) => text(code))
    .filter((code) => code !== "")
    .map((code) => {
      const key = BLOCKER_KEYS[code];
      return key ? translate(locale, key) : code;
    });
}

export function previewTemplate(value: unknown): WhatsAppTemplate | null {
  const preview = record(value);
  const template = record(preview?.template);
  if (!template) return null;
  const name = text(template.name);
  if (!name) return null;
  const variables = Array.isArray(template.variables)
    ? template.variables.filter(
        (item): item is string => typeof item === "string",
      )
    : [];
  return {
    name,
    language: text(template.language) || "en",
    variables,
  };
}

export function previewRecipient(value: unknown): WhatsAppRecipient | null {
  const preview = record(value);
  const recipient = record(preview?.recipient);
  if (!recipient) return null;
  return {
    present: recipient.present === true,
    masked: text(recipient.masked),
  };
}

export function previewConsentGranted(value: unknown): boolean {
  const preview = record(value);
  const consent = record(preview?.consent);
  return consent?.granted === true;
}

export function previewCurfewAllowed(value: unknown): boolean {
  const preview = record(value);
  const curfew = record(preview?.curfew);
  return curfew?.allowed_now === true;
}

export function previewRelease(value: unknown): string {
  const preview = record(value);
  const curfew = record(preview?.curfew);
  const release = text(curfew?.release_at_utc);
  // 2026-11-22T03:00:00+00:00 -> "07:00" is the GST label the copy promises;
  // the API already carries release_at_gst in the curfew reason, so the UTC
  // string is shown verbatim when present rather than re-derived here.
  return release ? release.slice(11, 16) : "";
}

export function previewSendable(value: unknown): boolean {
  const preview = record(value);
  return preview?.sendable === true;
}

export function previewBlockers(
  value: unknown,
  locale: Locale = "en",
): string[] {
  const preview = record(value);
  return blockerLabels(preview?.blockers, locale);
}

export function previewTone(value: unknown): Tone {
  return previewSendable(value) ? "good" : "warning";
}
