// Proactive rail helpers. A Pulse event already arrives with a plain-English
// headline from `/api/v1/agent/pulse`; this module owns the fallbacks, the
// status wording, unread tracking and the small context line a follow-up run
// receives. No React and no fetch, so the behaviour is unit-testable.

import type { AgentPulseEvent } from "./agentHome";
import type { ChatMessage, ChatThread } from "./chat";

export type CaughtDomain =
  | "clinic"
  | "grading"
  | "attendance"
  | "family"
  | "approvals"
  | "connector"
  | "policy"
  | "general";

export type CaughtTone =
  | "attention"
  | "calm"
  | "info"
  | "warning"
  | "critical"
  | "good"
  | "neutral";

export interface CaughtEvent {
  event_id: number;
  source?: string;
  event_type?: string;
  headline: string;
  detail: string;
  domain: string;
  tone: string;
  occurred_at?: string | null;
  status: string;
  goal_id?: string | null;
  goal_status?: string | null;
}

export interface CaughtThreadResponse {
  status: string;
  school_id: string;
  event: CaughtEvent;
  thread: ChatThread;
  messages: ChatMessage[];
  created: boolean;
}

export interface CaughtStatus {
  label: string;
  tone: CaughtTone;
}

const DOMAIN_BY_SOURCE: Record<string, CaughtDomain> = {
  clinic: "clinic",
  grading: "grading",
  attendance: "attendance",
  sis: "attendance",
  family: "family",
  approvals: "approvals",
  connector: "connector",
  policy: "policy",
};

export function domainOf(event: {
  domain?: string;
  source?: string;
  event_type?: string;
}): CaughtDomain {
  if (event.domain && event.domain in DOMAIN_BY_SOURCE) {
    return event.domain as CaughtDomain;
  }
  const source = String(event.source ?? "").toLowerCase();
  if (source in DOMAIN_BY_SOURCE) return DOMAIN_BY_SOURCE[source];
  const type = String(event.event_type ?? "").toLowerCase();
  if (type.startsWith("clinic.")) return "clinic";
  if (type.startsWith("grading.")) return "grading";
  if (type.startsWith("attendance.")) return "attendance";
  if (type.startsWith("family.")) return "family";
  if (type.startsWith("approval.")) return "approvals";
  if (type.startsWith("connector.")) return "connector";
  if (type.startsWith("policy.")) return "policy";
  return "general";
}

export function headlineOf(event: Pick<AgentPulseEvent, "headline">): string {
  return (event.headline ?? "").trim() || "Something changed at school";
}

export function detailOf(event: Pick<AgentPulseEvent, "detail">): string {
  return (event.detail ?? "").trim() || "I saved it here so it does not get lost.";
}

export function isVisible(event: Pick<AgentPulseEvent, "status">): boolean {
  return String(event.status ?? "").toUpperCase() !== "IGNORED";
}

/**
 * Three grounded next moves for a caught conversation. They fill the composer
 * instead of sending: the principal can edit the wording before a run starts.
 */
export function caughtSuggestions(domain: CaughtDomain | string): string[] {
  switch (domain) {
    case "clinic":
      return ["Summarise the clinic visit", "Check the clinic policy", "Draft a family note"];
    case "grading":
      return ["Summarise the grading queue", "Check the marking guide", "Prepare moderation"];
    case "attendance":
      return ["Find the attendance pattern", "Check the attendance policy", "Draft the next notice"];
    case "family":
      return ["Summarise the family message", "Check the family history", "Draft a reply"];
    case "approvals":
      return ["Show the approval changes", "Check what else is waiting"];
    case "connector":
    case "policy":
    case "general":
      return ["What changed?", "Does it need action?"];
    default:
      return ["What changed?", "Does it need action?"];
  }
}

//: Events that leave a human with something to do. Everything else is a
//: settled note ("you approved it", "the sync finished") and must not claim to
//: be waiting for the principal.
const WAITING_EVENTS = new Set([
  "clinic.episode.opened",
  "grading.submission.received",
  "family.notification.received",
  "attendance.risk.detected",
]);

/**
 * One label per card. The map is deliberately about what the principal should
 * do next, not about the internal run state.
 */
export function caughtStatus(event: {
  status: string;
  goal_status?: string | null;
  goal_id?: string | null;
  event_type?: string | null;
}): CaughtStatus {
  if (event.status === "FAILED") {
    return { label: "I couldn't finish", tone: "critical" };
  }
  if (event.status === "PROCESSING") {
    return { label: "Looking now", tone: "warning" };
  }
  switch (event.goal_status) {
    case "WAITING_APPROVAL":
      return { label: "Waiting for your approval", tone: "warning" };
    case "WAITING_INPUT":
      return { label: "Needs your input", tone: "warning" };
    case "WAITING_EVENT":
      return { label: "Waiting on a school event", tone: "warning" };
    case "FAILED":
      return { label: "Needs attention", tone: "critical" };
    case "CANCELLED":
      return { label: "Stopped", tone: "neutral" };
  }
  if (event.goal_id) {
    return { label: "I looked into it", tone: "good" };
  }
  const actionable = WAITING_EVENTS.has(String(event.event_type ?? ""));
  if (event.status === "PENDING") {
    return actionable
      ? { label: "Waiting for you", tone: "attention" }
      : { label: "Noted", tone: "calm" };
  }
  if (event.status === "PROCESSED") {
    return actionable
      ? { label: "Ready for you", tone: "neutral" }
      : { label: "Noted", tone: "neutral" };
  }
  return { label: "Saved", tone: "neutral" };
}

const GST_ZONE = "Asia/Dubai";

function gstParts(value: string): { day: string; month: string; year: string } | null {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  try {
    const format = new Intl.DateTimeFormat("en-GB", {
      timeZone: GST_ZONE,
      day: "numeric",
      month: "short",
      year: "numeric",
    });
    const parts = format.formatToParts(date);
    const pick = (type: string) =>
      parts.find((part) => part.type === type)?.value ?? "";
    return { day: pick("day"), month: pick("month"), year: pick("year") };
  } catch {
    return null;
  }
}

/**
 * "Just caught" is reserved for something that actually happened minutes ago.
 * An unseen item from last week is still new to the principal, but calling it
 * "just caught" would contradict the date on its card.
 */
export function caughtFreshness(
  value: string | null | undefined,
  nowMs: number = Date.now(),
): "fresh" | "recent" {
  if (!value) return "recent";
  const parsed = Date.parse(value);
  if (Number.isNaN(parsed)) return "recent";
  return nowMs - parsed <= 10 * 60_000 ? "fresh" : "recent";
}

/** A short, honest age; an unreadable timestamp is better omitted than guessed. */
export function relativeTime(
  value: string | null | undefined,
  nowMs: number = Date.now(),
): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const diff = Math.max(0, nowMs - date.getTime());
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (diff < minute) return "just now";
  if (diff < hour) {
    const minutes = Math.max(1, Math.floor(diff / minute));
    return `${minutes} min ago`;
  }
  if (diff < day) {
    const hours = Math.max(1, Math.floor(diff / hour));
    return `${hours} hr${hours === 1 ? "" : "s"} ago`;
  }
  if (diff < 2 * day) return "Yesterday";
  const parts = gstParts(value);
  if (!parts) return "";
  const current = gstParts(new Date(nowMs).toISOString());
  if (current && parts.year !== current.year) {
    return `${parts.day} ${parts.month} ${parts.year}`;
  }
  return `${parts.day} ${parts.month}`;
}

/**
 * The follow-up run gets the card's description as context. It is not written
 * into the transcript: the principal still sees only their own words.
 */
const DOMAIN_PHRASE: Record<CaughtDomain, string> = {
  clinic: "a clinic visit",
  grading: "a grading item",
  attendance: "an attendance case",
  family: "a family message",
  approvals: "an approval",
  connector: "a school-system update",
  policy: "a policy update",
  general: "a school change",
};

export function caughtContext(event: {
  headline?: string;
  detail?: string;
  domain?: string;
  source?: string;
  event_type?: string;
}): string {
  const phrase = DOMAIN_PHRASE[domainOf(event)];
  const value =
    `This is a follow-up to a proactive item about ${phrase}: ` +
    `${headlineOf(event)}. ${detailOf(event)}`;
  return value.length > 580 ? `${value.slice(0, 577)}…` : value;
}

// ---------------------------------------------------------------------------
// Unread tracking
// ---------------------------------------------------------------------------

const SEEN_KEY = "alan.caught.seen.v1";
const SEEN_LIMIT = 300;

/** A storage failure (private mode, quota) must never break the rail. */
export function readSeenEvents(): Set<number> {
  try {
    const raw = window.localStorage.getItem(SEEN_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(
      parsed
        .map((value) => Number(value))
        .filter((value) => Number.isFinite(value) && value > 0),
    );
  } catch {
    return new Set();
  }
}

export function markEventsSeen(ids: number[]): void {
  if (ids.length === 0) return;
  try {
    const seen = readSeenEvents();
    for (const id of ids) {
      if (Number.isFinite(id) && id > 0) seen.add(id);
    }
    const trimmed = Array.from(seen).slice(-SEEN_LIMIT);
    window.localStorage.setItem(SEEN_KEY, JSON.stringify(trimmed));
  } catch {
    // The dot is a convenience; a blocked localStorage is not an error.
  }
}

export function unseenEvents<T extends Pick<AgentPulseEvent, "event_id">>(
  events: T[],
  seen: Set<number>,
): T[] {
  return events.filter((event) => !seen.has(event.event_id));
}

export interface CaughtGroup<T> {
  event: T;
  count: number;
  events: T[];
}

/**
 * Collapse a newest-first list into one card per event type.
 *
 * A real school produces several of the same event at once (ten submissions
 * arriving for grading). Showing ten identical cards would push every other
 * domain off the rail, so the newest event represents the type and the card
 * carries the count.
 */
export function groupCaughtEvents<
  T extends Pick<AgentPulseEvent, "event_id" | "event_type" | "headline">,
>(events: T[]): CaughtGroup<T>[] {
  const order: string[] = [];
  const groups = new Map<string, CaughtGroup<T>>();
  for (const event of events) {
    const key = String(event.event_type ?? "").trim() || headlineOf(event);
    const existing = groups.get(key);
    if (existing) {
      existing.count += 1;
      existing.events.push(event);
      continue;
    }
    groups.set(key, { event, count: 1, events: [event] });
    order.push(key);
  }
  return order.map((key) => groups.get(key) as CaughtGroup<T>);
}
