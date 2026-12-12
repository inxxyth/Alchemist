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
  /** How the role was resolved: signed host token, session, or least privilege. */
  role_source?: "host" | "session" | "default" | string;
  host_role?: string;
  host?: { adapter: string; display_name: string };
  permissions: string[];
  /**
   * `domain:action` permission strings from the RBAC contract. This is the
   * frontend source of truth when present. While the backend rolls out it can
   * be absent, so every reader must fall back to `permissions`.
   */
  scopes?: string[];
  /** Bumps when a role/scope assignment changes; checked on sensitive actions. */
  perm_version?: number;
  /** Resolved role names from the host mapping. */
  roles?: string[];
  /** True when a password sign-in used a temporary password that must be changed. */
  must_change_password?: boolean;
  expires_at: number | null;
  csrf_token?: string | null;
}

export interface HostPluginConfig {
  embed_url: string;
  frame_ancestors: string[];
  bridge_origins: string[];
  fallback: "extension" | "none";
}

export interface HostIntegrationCard {
  status: string;
  adapter: string;
  host_id: string;
  display_name: string;
  host_status: "FIXTURE" | "CONFIGURED" | string;
  missing_input: string | null;
  missing_input_code?: string | null;
  role_source: string;
  host_role: string;
  mapped_role: string;
  role_mapped: boolean;
  embed_url: string;
  frame_ancestors: string[];
  bridge_origins: string[];
  fallback: string;
  can_write: boolean;
  approval_required: boolean;
  available_roles: string[];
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
  host_id?: string;
  role_map?: Record<string, string>;
  theme?: Record<string, string>;
  branding?: Record<string, unknown>;
  policy_pack?: { path?: string };
  plugin?: HostPluginConfig;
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

export interface ApprovalRejectionMemory {
  memory_id?: number | null;
  scope?: string;
  key?: string;
  actor?: string;
  source?: string;
  confidence?: number;
  note?: string;
  action_id?: string;
  rejected_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ApprovalRejection {
  action_id?: string;
  action?: string;
  note: string;
  rejected_at?: string | null;
  memory?: ApprovalRejectionMemory | null;
  restaged_as?: string[];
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
  rejection?: ApprovalRejection | null;
}

export interface RejectedAction extends PendingAction {
  rejection_reason?: string | null;
  rejection?: ApprovalRejection | null;
}

export interface RejectedActionsResponse {
  status: string;
  school_id: string;
  count: number;
  rejected_actions: RejectedAction[];
}

export interface RestageResponse {
  status: string;
  created: boolean;
  idempotent: boolean;
  source_action_id: string;
  new_action_id: string;
  action: string;
  school_id: string;
  note: string;
  approval?: ApprovalDetail | null;
  elapsed_ms: number;
  message: string;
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

export interface SubstituteProgressRow {
  leave_id: number;
  teacher_name: string;
  leave_date: string | null;
  periods: number;
  reason: string;
  subject_needed: string | null;
  status: string;
  cover: string;
  cover_status: string;
}

export interface SubstituteProgressResponse {
  status: string;
  school_id: string;
  as_of: string;
  summary: {
    total: number;
    pending: number;
    committed: number;
    assigned: number;
    teachers: number;
    periods: number;
  };
  count: number;
  items: SubstituteProgressRow[];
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
  | "NEEDS_INPUT"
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

// ---------------------------------------------------------------------------
// Clinic (CLINIC-1)
// ---------------------------------------------------------------------------

export interface ClinicCatalog {
  arrival_sources: string[];
  triage_levels: string[];
  attendance_effects: string[];
  outcomes: string[];
  action_codes: string[];
  episode_statuses: string[];
  medication_routes: string[];
  followup_sources: string[];
  followup_owners: string[];
  followup_reasons: string[];
  complaints: { code: string; label: string }[];
  outbreak_complaints: string[];
  injury_complaints: string[];
  medications: { code: string; label: string }[];
  medication_consent_prefix: string;
  medication_consent_any: string;
  languages: string[];
  pattern_kinds: string[];
  thresholds: Record<string, number | string>;
}

export interface ClinicCatalogResponse {
  status: string;
  school_id: string;
  catalog: ClinicCatalog;
}

export interface ClinicStudent {
  student_id: number;
  source_student_id?: string | null;
  first_name: string;
  last_name: string;
  grade_level: number;
  preferred_language?: string;
  parent_full_name?: string;
  parent_email?: string;
  parent_email_present?: boolean;
  vaccination_status?: string;
  vaccination_expiry?: string | null;
  is_active?: boolean;
}

export interface ClinicProfile {
  profile_id?: number;
  school_id?: string;
  student_id: number;
  allergies: Record<string, unknown>[];
  chronic_conditions: Record<string, unknown>[];
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  notes?: string | null;
}

export interface ClinicConsent {
  token_hash_prefix: string;
  policy_slug: string;
  expires_at?: string | null;
  consumed_at?: string | null;
  consent_given: boolean;
  valid: boolean;
}

export interface ClinicCompletenessCheck {
  code: string;
  ok: boolean;
  detail: string;
  approval_status?: string | null;
}

export interface ClinicCompleteness {
  checks: ClinicCompletenessCheck[];
  missing: string[];
  ready_to_close: boolean;
  status: string;
}

export interface ClinicRecommendation {
  recommended_action: string;
  human_decision_required: boolean;
  why: string[];
  temperature_c?: number | null;
  triage_level: string;
  policy_clause?: Record<string, unknown>;
}

export interface ClinicEpisode {
  episode_id: number;
  school_id: string;
  student_id: number;
  opened_at: string;
  closed_at?: string | null;
  opened_by: string;
  arrival_source: string;
  presenting_complaint: string;
  complaint_detail?: string | null;
  triage_level: string;
  temperature_c?: number | null;
  attendance_effect: string;
  attendance_minutes?: number | null;
  attendance_approval_id?: string | null;
  notification_required: boolean;
  notification_approval_id?: string | null;
  outcome?: string | null;
  disposition_reason?: string | null;
  follow_up_due?: string | null;
  safeguarding_flag: boolean;
  status: string;
  incomplete_reason?: string | null;
  episode_hash?: string | null;
  student?: ClinicStudent;
  first_name?: string;
  last_name?: string;
  grade_level?: number;
  observations?: ClinicObservation[];
  actions?: ClinicAction[];
  medications?: ClinicMedication[];
  followups?: ClinicFollowup[];
  approvals?: Record<string, unknown>;
  completeness?: ClinicCompleteness;
  recommendation?: ClinicRecommendation;
  already_closed?: boolean;
  [key: string]: unknown;
}

export interface ClinicObservation {
  observation_id: number;
  episode_id: number;
  student_id: number;
  observed_at: string;
  kind: string;
  code: string;
  value_text?: string | null;
  value_num?: number | null;
  unit?: string | null;
  recorded_by: string;
}

export interface ClinicAction {
  clinic_action_id: number;
  episode_id: number;
  student_id: number;
  action_code: string;
  status: string;
  detail?: Record<string, unknown>;
  approval_id?: string | null;
  acted_by: string;
  acted_at: string;
}

export interface ClinicMedication {
  medication_id: number;
  episode_id: number;
  student_id: number;
  medication_code: string;
  medication_name: string;
  dose: string;
  route: string;
  status: string;
  consent_policy_slug?: string | null;
  refusal_code?: string | null;
  refusal_reason?: string | null;
  approval_id?: string | null;
  administered_by?: string | null;
  administered_at?: string | null;
  created_at?: string;
}

export interface ClinicPattern {
  pattern_id: string;
  kind: string;
  severity: "critical" | "warning" | "info" | string;
  title: string;
  detail: string;
  student_id?: number | null;
  episode_ids: number[];
  counts: Record<string, unknown>;
  recommended_owner: string;
  policy_risk_type: string;
  policy_clause?: Record<string, unknown>;
  notifiable_parent_message: boolean;
  evidence?: Record<string, unknown>[];
}

export interface ClinicPatternResponse {
  status: string;
  generated_at: string;
  window: Record<string, unknown>;
  thresholds: Record<string, unknown>;
  patterns: ClinicPattern[];
  counts: Record<string, number>;
  top_pattern?: ClinicPattern | null;
  top_episode_id?: number | null;
  top_notification_episode_id?: number | null;
  top_needs_followup: boolean;
  top_student_id?: number | null;
}

export interface ClinicFollowup {
  followup_id: number;
  school_id: string;
  student_id?: number | null;
  episode_id?: number | null;
  source: string;
  reason_code: string;
  reason: string;
  detail?: Record<string, unknown>;
  owner: string;
  due_date: string;
  status: string;
  completed_at?: string | null;
  completed_by?: string | null;
  created_by: string;
  idempotent?: boolean;
}

export interface ClinicEvidencePack {
  status?: string;
  school_id: string;
  window: Record<string, unknown>;
  episodes: ClinicEpisode[];
  observations: ClinicObservation[];
  actions: ClinicAction[];
  medications: ClinicMedication[];
  followups: ClinicFollowup[];
  patterns: ClinicPattern[];
  incident_drafts: Record<string, unknown>[];
  policy_citations: Record<string, unknown>[];
  counts: Record<string, number>;
  pack_hash: string;
  generated_at: string;
}

export interface ClinicIncidentReport {
  status: string;
  school_id: string;
  incident_ref: string;
  draft_only: boolean;
  human_review_required: boolean;
  hash: string;
  [key: string]: unknown;
}

export interface ClinicMedicationCheck {
  allowed: boolean;
  refusal_code?: string | null;
  reason?: string;
  evidence?: Record<string, unknown>[];
  consent?: Record<string, unknown> | null;
  allergies?: Record<string, unknown>[];
  policy_clause?: Record<string, unknown> | null;
  profile_id?: number | null;
}

export interface ClinicStudentSummaryResponse {
  status: string;
  school_id: string;
  student: ClinicStudent;
  profile: ClinicProfile;
  consents: ClinicConsent[];
  recent_episodes: ClinicEpisode[];
  recent_visit_count_30d: number;
  vaccination: Record<string, unknown>;
  open_followups: ClinicFollowup[];
}

export interface ClinicIssueConsentResponse {
  status: string;
  school_id: string;
  student_id: number;
  token: string;
  token_hash_prefix: string;
  policy_slug: string;
  expires_at: string;
  consent_url: string;
  single_use: boolean;
}

// ---------------------------------------------------------------------------
// GRADING-1 — assessment → submission → evidence → moderation → publish
// ---------------------------------------------------------------------------

export interface GradingQuestion {
  question_id?: number;
  assessment_id?: number;
  question_no: number;
  question_type: string;
  prompt: string;
  max_marks: number;
  answer_key?: Record<string, unknown>;
  rubric?: {
    criteria?: { criterion_id?: string; title?: string; max_marks?: number }[];
    source_scheme_type?: string;
    max_marks?: number;
    [key: string]: unknown;
  };
  cognitive_dimension?: string | null;
  language?: string;
  media_required?: boolean;
}

export interface GradingAssessment {
  assessment_id: number;
  school_id: string;
  title: string;
  subject: string;
  grade_level: number;
  curriculum_track: string;
  language: string;
  total_marks: number;
  rubric_code?: string | null;
  grade_boundaries: Record<string, number>;
  status: string;
  created_by: string;
  created_at?: string;
  updated_at?: string;
  question_count?: number;
  submission_count?: number;
  questions?: GradingQuestion[];
}

export interface GradingEvidenceItem {
  criterion_id?: string;
  criterion?: string;
  awarded?: number | null;
  max_marks?: number | null;
  matched_evidence?: string[];
  rationale?: string;
  cognitive_dimension?: string;
}

export interface GradingAnswer {
  answer_id: number;
  submission_id: number;
  question_id: number;
  question_no: number;
  question_type: string;
  prompt?: string;
  response_text?: string | null;
  response_media_ref?: string | null;
  ocr_text?: string | null;
  ocr_confidence?: number | null;
  score: number | null;
  max_score: number;
  confidence: number | null;
  requires_human_review: boolean;
  review_reasons: string[];
  evidence: GradingEvidenceItem[];
  engine?: string | null;
  candidate_ref?: string;
  graded_at?: string | null;
}

export interface GradingReview {
  review_id: number;
  answer_id?: number | null;
  reviewer: string;
  decision: string;
  previous_score?: number | null;
  new_score?: number | null;
  reason: string;
  created_at: string;
}

export interface GradingRun {
  run_id: string;
  status: string;
  engine?: string | null;
  llm_calls?: number;
  latency_ms?: number | null;
  evidence_hash?: string | null;
  started_at?: string;
  ended_at?: string | null;
}

export interface GradingSubmission {
  submission_id: number;
  assessment_id: number;
  student_id: number;
  external_submission_id?: string | null;
  source_system: string;
  status: string;
  total_score?: number | null;
  max_score?: number | null;
  percentage?: number | null;
  confidence?: number | null;
  final_grade?: string | null;
  engine?: string | null;
  requires_human_review: boolean;
  review_reasons: string[];
  anomaly_reasons: string[];
  evidence_hash?: string | null;
  graded_at?: string | null;
  published_at?: string | null;
  created_at?: string;
  candidate_ref?: string;
  assessment_title?: string;
  answers: GradingAnswer[];
  reviews: GradingReview[];
  runs: GradingRun[];
  grade_submission?: {
    submission_id: number;
    source_system: string;
    raw_score?: number | null;
    max_score?: number | null;
    anomaly_status?: string;
    created_at?: string;
  } | null;
  idempotent?: boolean;
}

export interface GradingQueueItem {
  submission_id: number;
  assessment_id: number;
  student_id: number;
  status: string;
  total_score?: number | null;
  max_score?: number | null;
  percentage?: number | null;
  confidence?: number | null;
  final_grade?: string | null;
  requires_human_review: boolean;
  review_reasons: string[];
  anomaly_reasons: string[];
  created_at?: string;
  graded_at?: string | null;
}

export interface GradingQuestionStat {
  question_no: number;
  question_type: string;
  max_marks: number;
  answers: number;
  scored: number;
  average_pct: number | null;
  review_rate: number;
  blank_rate: number;
}

export interface GradingRubricGap {
  criterion_id: string;
  criterion?: string | null;
  attempts: number;
  evidence_coverage: number;
  awarded_ratio: number;
}

export interface GradingAnalytics {
  status: string;
  school_id: string;
  assessment_id?: number | null;
  thresholds: Record<string, number>;
  submission_counts: Record<string, number>;
  total_submissions: number;
  score_buckets: Record<string, number>;
  questions: GradingQuestionStat[];
  review_reasons: Record<string, number>;
  anomaly_counts: Record<string, number>;
  rubric_gaps: GradingRubricGap[];
  no_student_identifiers: boolean;
}

export interface AttendanceIssue {
  student_id: number;
  student_name: string;
  issue_type: "ABSENCE" | "LATENESS" | string;
  late_count: number;
  first_name?: string | null;
  last_name?: string | null;
  grade_level?: number | null;
  school_name?: string | null;
  parent_full_name?: string | null;
  family_id?: string | null;
  preferred_language?: string | null;
  channel: string;
  to?: string | null;
  recipient_present: boolean;
  effective_days: number;
  raw_days: number;
  double_counted_dates: string[];
  absence_dates: string[];
  last_absence_date?: string | null;
  sen_exempt: boolean;
  stage: string;
  stage_label: string;
  stage_description?: string;
  priority: string;
  window: { since: string; until: string };
  outreach_status: string;
  reason_code?: string | null;
  existing_approval_id?: string | null;
  last_sent_stage?: string | null;
  last_sent_at?: string | null;
  cooldown_until?: string | null;
}

export interface AttendanceScanResponse {
  status: string;
  school_id: string;
  generated_at: string;
  window: { since: string; until: string };
  channel: string;
  min_stage: string;
  include_lateness?: boolean;
  late_threshold?: number;
  public_holidays: string[];
  count: number;
  counts_by_stage: Record<string, number>;
  counts_by_status: Record<string, number>;
  issues: AttendanceIssue[];
}

export interface AttendanceStageBody {
  student_ids?: number[];
  grade_level?: number;
  since?: string;
  until?: string;
  min_stage?: string;
  channel?: "email" | "whatsapp";
  language?: string;
  priority?: string;
  include_sen_support?: boolean;
  include_lateness?: boolean;
  late_threshold?: number;
  consolidate_family?: boolean;
  dry_run?: boolean;
  force?: boolean;
  batch_label?: string;
  public_holidays?: string[];
  now_utc?: string;
}

export interface AttendanceStageItem {
  student_id?: number;
  student_name?: string;
  student_ids?: number[];
  student_names?: string[];
  consolidated?: boolean;
  outreach_keys?: string[];
  grade_level?: number | null;
  stage?: string;
  channel?: string;
  language?: string;
  to?: string | null;
  effective_days?: number;
  status: string;
  reason_code?: string | null;
  approval_id?: string | null;
  outreach_key?: string | null;
  allowed_now?: boolean;
  release_at_utc?: string | null;
  subject?: string | null;
  body?: string | null;
  cooldown_until?: string | null;
  last_sent_stage?: string | null;
  detail?: string | null;
}

export interface AttendanceStageResponse {
  status: string;
  batch_id: string;
  school_id: string;
  channel: string;
  dry_run: boolean;
  batch_label?: string | null;
  truncated?: boolean;
  count: number;
  counts: Record<string, number>;
  items: AttendanceStageItem[];
  detail?: string | null;
}

export interface AttendanceOutreachRow {
  outreach_id: number;
  batch_id: string;
  school_id: string;
  student_id: number;
  outreach_key: string;
  channel: string;
  escalation_stage: string;
  effective_days: number;
  absence_dates: string[];
  language: string;
  status: string;
  approval_id?: string | null;
  outbox_id?: number | null;
  provider_message_id?: string | null;
  last_error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  sent_at?: string | null;
  delivered_at?: string | null;
  read_at?: string | null;
  approval_status?: string | null;
}

export interface AttendanceCalendarEntry {
  calendar_id: number;
  school_id: string;
  calendar_date: string;
  kind: string;
  label?: string | null;
  created_at?: string | null;
}

export interface AttendanceCalendarResponse {
  status: string;
  school_id: string;
  count: number;
  entries: AttendanceCalendarEntry[];
}

export interface AttendanceCalendarUpdateBody {
  action: "ADD" | "REMOVE";
  dates: string[];
  kind?: string;
  label?: string;
}

export interface AttendanceOutreachResponse {
  status: string;
  school_id: string;
  count: number;
  items: AttendanceOutreachRow[];
}

export interface ApprovalBatchResponse {
  status: string;
  batch_id: string;
  school_id: string;
  decision: string;
  requested: number;
  counts: Record<string, number>;
  items: Array<{
    action_id: string;
    student_id?: number | null;
    status: string;
    message?: string | null;
    outbox_id?: number | null;
    error?: string | null;
    detail?: unknown;
  }>;
}
