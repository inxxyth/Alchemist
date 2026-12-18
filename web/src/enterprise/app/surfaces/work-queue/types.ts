import type { Locale } from "../../i18n";
import type { SessionActor } from "../../session";

export type { Locale, SessionActor };

export type WorkItemStatus =
  | "OPEN"
  | "IN_PROGRESS"
  | "WAITING_APPROVAL"
  | "BLOCKED"
  | "DONE"
  | "CANCELLED"
  | string;

export type TaskFilter = "all" | "open" | "mine" | "waiting" | "blocked" | "done";

export type TaskLane = "agent" | "human" | "waiting" | "handoff" | "routine";

export interface DecisionLogEntry {
  sequence: number;
  at: string;
  actor_id: string;
  event: string;
  note: string;
  approval_id: string | null;
  outbox_id: string | null;
  outcome_ref: string | null;
}

export interface WorkItem {
  item_id: string;
  group_id?: string;
  school_id?: string;
  title: string;
  source: string;
  owner_id: string;
  status: WorkItemStatus;
  due_at: string | null;
  evidence_refs: string[];
  approval_id: string | null;
  requires_gate: boolean;
  created_at: string;
  updated_at: string;
  decision_log: DecisionLogEntry[];
  overdue?: boolean;
  sla_status?: "CLOSED" | "OVERDUE" | "ON_TRACK" | string;
  sla_escalation?: string | null;
}

export interface TasksResponse {
  items: WorkItem[];
  count: number;
}

export interface CreateTaskInput {
  title: string;
  source: string;
  owner_id?: string;
  due_at?: string;
  evidence_refs?: string[];
  approval_id?: string;
  requires_gate?: boolean;
  note?: string;
}

export interface CompleteTaskInput {
  note?: string;
  outcome_ref?: string;
}

export interface HandoffItem {
  handoff_id: string;
  item_id: string;
  title: string;
  sequence?: number;
  at?: string;
  actor_id?: string;
  from_owner_id?: string | null;
  to_owner_id?: string | null;
  current_owner_id?: string | null;
  reason?: string;
  current_status?: string;
}

export interface HandoffsResponse {
  handoffs: HandoffItem[];
  count: number;
}

export interface CreateHandoffInput {
  item_id: string;
  to_owner_id: string;
  reason: string;
}

export interface CreateHandoffResponse {
  item: WorkItem;
  handoff: HandoffItem;
}

export interface DecisionItem extends DecisionLogEntry {
  decision_id: string;
  item_id: string;
  title: string;
}

export interface DecisionsResponse {
  decisions: DecisionItem[];
  count: number;
}

export interface PolicyCheck {
  name?: string;
  check?: string;
  rule?: string;
  status?: string;
  passed?: boolean;
  detail?: string;
  note?: string;
  [key: string]: unknown;
}

export interface ApprovalItem {
  approval_id: string;
  status: string;
  action_type: string;
  action_type_label?: string;
  action_class: string;
  action_class_label?: string;
  autonomy_level: string;
  autonomy_label?: string;
  title: string;
  rationale: string;
  destination: string;
  destination_label?: string;
  channel?: string;
  channel_label?: string;
  audience?: string;
  subject?: string;
  body?: string;
  prepared_by: string;
  required_approver_roles: string[];
  created_at: string;
  expires_at: string;
  decided_at?: string | null;
  decision_reason: string;
  evidence_count: number;
  evidence_ids: string[];
  linked_investigations: string[];
  risk_notes: string[];
  recommendation: string;
  preview_only: boolean;
  deferred: boolean;
  origin: string;
  origin_label: string;
  why_this: string;
  outcome: string;
  outcome_label: string;
  next_step: string;
  rework_prompt: string;
  requires_dual_approval?: boolean;
  approver_ids?: string[];
  recipients?: string[];
  policy_checks?: PolicyCheck[];
  content_hash?: string;
  message?: string;
}

export interface ApprovalCounts {
  pending: number;
  deferred: number;
  approved: number;
  rejected: number;
}

export type OutboxStatus = "RUNNING" | "SUCCEEDED" | "FAILED" | "DEAD_LETTER" | string;

export interface OutboxRecord {
  id: string;
  approval_id: string;
  action_type?: string;
  action_class?: string;
  idempotency_key?: string;
  status: OutboxStatus;
  attempts: number;
  max_attempts: number;
  result?: unknown;
}

export interface ApprovalsResponse {
  approvals: ApprovalItem[];
  counts: ApprovalCounts;
  outbox_records: OutboxRecord[];
}

export interface StageApprovalInput {
  action_type: string;
  action_class: string;
  autonomy_level: string;
  payload: Record<string, unknown>;
  destination: string;
  recipients?: string[];
  idempotency_key: string;
  expires_at?: string;
  expires_in_minutes?: number;
  recommendation?: string;
  risk_notes?: string[];
  evidence_ids?: string[];
  metric_definitions?: Array<Record<string, unknown>>;
  policy_checks?: PolicyCheck[];
}

export interface ExecuteApprovalResponse {
  approval_id: string;
  status: string;
  replayed: boolean;
  outbox: OutboxRecord | null;
  result: unknown;
  message: string;
}

export interface DecisionResponse extends ApprovalItem {
  message?: string;
}

export interface NotificationItem {
  notification_id: string;
  approval_id: string;
  channel: string;
  priority_score: number;
  why_visible: string;
  disposition: string;
  content_hash: string;
  at: string;
  status: "pending" | "dismissed" | "acknowledged" | string;
  outbound_sent: boolean;
}

export interface NotificationCounts {
  pending: number;
  dismissed: number;
  acknowledged: number;
}

export interface QuietHoursState {
  active?: boolean;
  start?: string;
  end?: string;
  timezone?: string;
}

export interface DigestState {
  scheduled?: boolean;
  next_at?: string | null;
  channel?: string;
}

export interface NotificationsResponse {
  notifications: NotificationItem[];
  counts: NotificationCounts;
  delivery_mode: string;
  quiet_hours?: QuietHoursState | null;
  digest?: DigestState | null;
}

export interface NotificationActionResponse {
  notification_id: string;
  approval_id: string;
  status: string;
  outbound_sent: boolean;
  message?: string;
}

export interface WorkQueueApiOptions {
  baseUrl?: string;
  fetchImpl?: (input: string, init?: RequestInit) => Promise<Response>;
  readCsrf?: () => string | null;
}

export interface WorkQueueSurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: (input: string, init?: RequestInit) => Promise<Response>;
  baseUrl?: string;
  readCsrf?: () => string | null;
}
