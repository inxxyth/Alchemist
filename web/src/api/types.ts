export type Tone = "good" | "warning" | "serious" | "critical" | "neutral";

export interface AuthUser {
  person_id: string;
  name: string;
  email: string | null;
  role: string;
  school_id: string;
}

export interface AuthResponse {
  status: string;
  token: string;
  token_type: string;
  expires_in: number;
  expires_at: number;
  csrf_token?: string | null;
  user: AuthUser;
  permissions: string[];
}

export interface MeResponse {
  status: string;
  authenticated: boolean;
  auth_kind: string;
  user: AuthUser;
  permissions: string[];
  expires_at: number | null;
  csrf_token?: string | null;
}

export interface HostConfig {
  status?: string;
  adapter: string;
  display_name: string;
  base_url?: string;
  launch: {
    param: string;
    exchange_path: string;
  };
  role_map?: Record<string, string>;
  theme?: Record<string, string>;
  branding?: Record<string, unknown>;
  policy_pack?: { path?: string };
}

export interface Health {
  status: string;
  postgres: string;
  neo4j: string;
  graph?: {
    backend: string;
    neo4j: string;
    mode: string;
  };
  llm?: {
    provider?: string;
    model?: string;
    external_allowed?: boolean;
    external_env?: string;
    [key: string]: unknown;
  };
  /** M7.3: derived by /health — the one offline/hotspot claim the UI shows. */
  offline?: {
    active: boolean;
    profile?: string;
    label: string;
    components?: {
      inference: string;
      host: string;
      graph: string;
    };
    graph_fallback?: boolean;
    egress?: string[];
  };
  [key: string]: unknown;
}

export interface SyncStatus {
  connector: string;
  school_id: string;
  last_success_at?: string | null;
  last_error?: string | null;
  rows_in_last_sync?: Record<string, number>;
  watermark?: string | null;
  failures?: number;
  dead_letter?: Record<string, unknown> | null;
}

export interface SisStatus {
  status: string;
  tables: Record<string, boolean>;
  school_ids?: string[];
  detail?: string;
  connectors?: Record<string, unknown>;
  sync?: SyncStatus;
}

export interface PendingAction {
  action_id: string;
  action: string;
  category?: string;
  school_id?: string;
  reason?: string;
  status?: string;
  payload?: Record<string, unknown>;
  created_at?: string;
  resolved_at?: string | null;
  resolution?: string | null;
  executed_result?: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface ApprovalCheck {
  code: string;
  ok: boolean;
  severity: "blocker" | "warning" | string;
  detail: string;
  source: string;
}

export interface ApprovalReadiness {
  ready: boolean;
  checks: ApprovalCheck[];
  blockers: ApprovalCheck[];
  warnings: ApprovalCheck[];
  context: Record<string, unknown>;
  outbox?: {
    id: number;
    status: string;
    attempts: number;
    last_error?: string | null;
    dead_letter?: boolean;
  } | null;
  write_target?: string | null;
}

export interface ApprovalDetail extends PendingAction {
  basis?: Record<string, unknown>;
  readiness: ApprovalReadiness;
  write_target?: string | null;
  recipient?: {
    name?: string | null;
    emails?: string[];
    person_ids?: number[];
    source?: string;
  } | null;
}

export interface ApprovalsResponse {
  status: string;
  count: number;
  returned?: number;
  offset?: number;
  pending_actions: PendingAction[];
}

export interface ComplianceViolation {
  student_id: number | string;
  student_name: string;
  grade_level: number;
  emirate: string;
  risk_type: string;
  risk_detail: {
    vaccination_status?: string;
    attendance_rate?: number | null;
    max_days_overdue?: number;
  };
  governing_clause: {
    policy_title?: string;
    clause_number?: string;
    heading?: string;
    source_file?: string;
  };
}

export interface ComplianceResponse {
  status: string;
  generated_at: string;
  summary: string;
  total_students: number;
  violations: ComplianceViolation[];
  parent_notifications: Record<string, unknown>[];
  policy_citations: Record<string, unknown>[];
  risk_coverage: Record<string, unknown>;
  roi: Record<string, unknown>;
}

export interface CurriculumCompetency {
  code: string;
  name: string;
  description?: string;
  node_id: string;
  matched_keywords: string[];
  reason?: string;
  [key: string]: unknown;
}

export interface CurriculumCitation {
  source_file?: string | null;
  clause_number?: string | null;
  heading?: string | null;
  policy_title?: string | null;
  policy_reference?: string | null;
  standard_code?: string | null;
  [key: string]: unknown;
}

export interface CurriculumResponse {
  status: string;
  subject: string;
  grade_level: number;
  alignment_score: number;
  aligned_competencies: CurriculumCompetency[];
  gaps: CurriculumCompetency[];
  enhanced_lesson_plan: string;
  citations: CurriculumCitation[];
  node_ids: string[];
  roi: Record<string, unknown>;
}

export interface SubstituteCandidate {
  staff_id: number;
  full_name: string;
  email: string;
  subjects: string[];
  assigned: number;
  max_periods: number;
  capacity_remaining: number;
  subject_match_rule: string;
  cover_class: string;
  day_rate: number | null;
  recommendation_reason?: string;
}

export interface SubstituteResponse {
  status: string;
  leave_request: Record<string, unknown>;
  candidates: SubstituteCandidate[];
  recommended_substitute: SubstituteCandidate | null;
  schedule_update: Record<string, unknown>;
  notification_draft: Record<string, unknown>;
  roi: Record<string, unknown>;
}

export interface ExecutiveEvidenceRow {
  source: string;
  metric: string;
  school_id: string;
  grade_level: number;
  student_count: number;
  scope: string;
}

export interface ExecutiveResponse {
  status: string;
  query: string;
  interpreted_intents: string[];
  answer: string;
  graph_evidence: Record<string, unknown>[];
  citations: Record<string, unknown>[];
  data_sufficiency: string;
  refusal_reason?: string | null;
  sql_evidence: ExecutiveEvidenceRow[];
  evidence_sources: string[];
  roi: Record<string, unknown>;
}

export interface RoiResponse {
  engagement_id: string;
  currency: string;
  totals: Record<string, unknown>;
  per_unit: Record<string, unknown>[];
  per_service: Record<string, unknown>;
  method: string;
  scope_note: string;
  event_count: number;
  note?: string | null;
}

export interface GraphNode {
  id: string;
  label: string;
  type: "Student" | "RiskFlag" | "Standard" | string;
  detail?: string;
}

export interface GraphEdge {
  source: string;
  target: string;
  type: string;
}

export interface GraphResponse {
  status: string;
  school_id: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface AuditEntry {
  timestamp?: string;
  action?: string;
  outcome?: string;
  actor?: string;
  school_id?: string;
  detail?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface AuditResponse {
  status: string;
  school_id: string;
  since?: string | null;
  count: number;
  entries: AuditEntry[];
}

export interface ExecuteResponse {
  status: string;
  action_id: string;
  action: string;
  resolution: string;
  executed_result?: Record<string, unknown>;
  message: string;
}

export type AgentPhase =
  | "PLAN"
  | "ACT"
  | "OBSERVE"
  | "VERIFY"
  | "REVISE"
  | "PROPOSE";

export type AgentStatus =
  | "PLANNING"
  | "RUNNING"
  | "AWAITING_HUMAN"
  | "SUCCEEDED"
  | "REFUSED"
  | "BUDGET_EXCEEDED"
  | "FAILED";

export interface AgentPlanStep {
  step: number;
  tool?: string;
  args?: Record<string, unknown>;
  why?: string;
}

export interface AgentEvidence {
  kind?: string;
  id?: string;
  path?: string[];
  verified_path?: string | string[];
  standard_node_id?: string | null;
  policy_node_id?: string | null;
  clause_number?: string | null;
  policy_title?: string | null;
  source_file?: string | null;
  [key: string]: unknown;
}

export interface AgentCurfew {
  active?: boolean;
  allowed_now?: boolean;
  held_until?: string | null;
  window?: string;
  reason?: string;
}

export interface AgentGuardrails {
  target?: string;
  curfew?: AgentCurfew;
  pii_scrubbed?: string[];
  dom_readback?: string | null;
  save_clicked?: boolean | null;
}

export interface AgentObservation {
  summary?: string;
  plan?: AgentPlanStep[];
  plan_version?: number;
  guardrails?: AgentGuardrails;
  verified?: boolean;
  evidence_count?: number;
  [key: string]: unknown;
}

export interface AgentStep {
  step_id?: number;
  run_id?: string;
  step_no: number;
  phase: AgentPhase;
  tool?: string | null;
  status: string;
  observation?: AgentObservation | null;
  evidence?: AgentEvidence[];
  error_code?: string | null;
  error_detail?: string | null;
  approval_id?: string | null;
  outbox_id?: number | null;
  duration_ms?: number | null;
  [key: string]: unknown;
}

export interface AgentRun {
  run_id: string;
  school_id: string;
  actor?: string;
  session_role?: string;
  goal: string;
  intent?: string | null;
  status: AgentStatus;
  plan: AgentPlanStep[];
  plan_version: number;
  outcome?: Record<string, unknown> | null;
  refusal_code?: string | null;
  refusal_reason?: string | null;
  steps_used: number;
  max_steps: number;
  llm_calls: number;
  max_llm_calls: number;
  started_at?: string;
  ended_at?: string | null;
  steps?: AgentStep[];
  [key: string]: unknown;
}

export interface AgentRunList {
  status: string;
  school_id: string;
  count: number;
  runs: AgentRun[];
}

export interface AgentTool {
  name: string;
  summary: string;
  permission: string;
  effect: string;
  params: Record<string, unknown>;
}

export interface AgentToolList {
  status: string;
  tools: AgentTool[];
}

export interface SinkerField {
  key: string;
  label: string;
  selector: string;
  value: string;
  expected: string;
  observed: string;
  would_match: boolean;
  match_strategy: string;
  element_tag: string;
  dom_name: string;
  dom_id: string;
}

export interface SinkerPreview {
  status: string;
  approval_id: string;
  action: string;
  approval_status: string;
  portal_target: string;
  snapshot: string;
  profile_version: string;
  fields: SinkerField[];
  unresolved: string[];
  field_count: number;
  save_clicked: boolean;
  school_id: string;
}

export interface SinkerExecuteBody {
  action_id: string;
  portal_target: string;
  payload: Record<string, unknown>;
  drift?: string;
}

export interface SinkerExecuteResult {
  status?: string;
  sink_status?: string;
  evidence_sha256?: string;
  outbox_id?: number;
  idempotent?: boolean;
  save_clicked?: boolean;
  [key: string]: unknown;
}
