export interface EvidenceItem {
  evidence_id: string;
  metric_id: string;
  metric_version: string;
  query_id: string;
  query_plan_hash: string;
  source_system: string;
  source_scope: Record<string, unknown>;
  as_of: string;
  row_range_or_aggregate_hash: string;
  access_check: Record<string, unknown>;
  calculation: string;
  value: number | string | boolean | null;
  unit: string;
  caveats: string[];
  citations: Record<string, unknown>[];
}

export interface KpiTile {
  label: string;
  value: number | string | null;
  unit?: string;
  evidence_id?: string | null;
}

export interface DriverBar {
  label: string;
  value: number | null;
  unit?: string;
  evidence_id?: string | null;
  suppressed?: boolean;
  suppressed_reason?: string | null;
}

export interface TrendPoint {
  label: string;
  value: number | null;
  control_value: number | null;
  evidence_id?: string | null;
  control_evidence_id?: string | null;
  suppressed?: boolean;
}

export interface DecompositionData {
  tiles?: KpiTile[];
  bars?: DriverBar[];
  points?: TrendPoint[];
  value_label?: string;
  control_label?: string;
}

export interface Decomposition {
  id: string;
  kind: "kpi_tiles" | "driver_bars" | "trend_vs_control";
  title: string;
  data: DecompositionData;
}

export interface Finding {
  id: string;
  text: string;
  evidence_ids: string[];
}

export interface Hypothesis {
  rank: number;
  statement: string;
  evidence_grade: "A" | "B" | "C";
  confidence: string;
  rationale: string;
  evidence_ids: string[];
}

export interface ActionProposal {
  action_id: string;
  action_type: string;
  action_class: string;
  autonomy_level: string;
  title: string;
  destination: string;
  owner_role: string;
  effort: string;
  expected_effect: string;
  rationale: string;
  evidence_ids: string[];
  recipients: string[];
  payload: Record<string, unknown>;
}

export interface DataQualityFinding {
  code: string;
  severity: string;
  dataset: string;
  message: string;
  remediation: string;
  affected_scope: Record<string, unknown>;
}

export interface MetricDefinition {
  metric_id: string;
  version: string;
  title: string;
  definition: string;
  unit: string;
  aggregation: string;
  required_entities: string[];
  published_only?: boolean;
}

export interface InvestigationArtifact {
  artifact_id: string;
  version: string;
  topic: string;
  title: string;
  status: string;
  trigger_source: string;
  created_at: string;
  as_of: string;
  scope: Record<string, unknown>;
  assumptions: string[];
  metric_definitions: MetricDefinition[];
  data_quality: DataQualityFinding[];
  decompositions: Decomposition[];
  hypotheses: Hypothesis[];
  findings: Finding[];
  caveats: string[];
  evidence_ledger: EvidenceItem[];
  actions: ActionProposal[];
  follow_up: Record<string, unknown>;
}

export interface RefusalPayload {
  status?: string;
  code: string;
  message: string;
  missing?: string[];
  next_steps?: string[];
  audit_id?: string | null;
}

export interface TodayCard {
  card_id: string;
  bucket: string;
  title: string;
  summary: string;
  why_seeing_this: string;
  source_type: string;
  source_id: string;
  priority: number;
  created_at: string;
  approval_id?: string | null;
  evidence_ids: string[];
  due_date?: string | null;
  approval_status?: string | null;
  approval_deferred?: boolean;
  approval_decision_reason?: string | null;
  approval_decided_at?: string | null;
  approval_outcome_label?: string | null;
  approval_next_step?: string | null;
}

export interface TodayViewData {
  actor_id: string;
  group_id: string;
  school_id: string;
  generated_at: string;
  cards: TodayCard[];
  counts: Record<string, number>;
  empty: boolean;
  empty_message?: string | null;
}

export interface WorkspaceMessage {
  message_id: string;
  role: string;
  content: string;
  citations: Record<string, string>[];
  evidence_ids: string[];
  approval_ids: string[];
  tool_trace: { tool_name: string; kind: string; status: string; detail: string }[];
  follow_ups: string[];
  created_at: string;
}

export interface WorkspaceOutput {
  output_id: string;
  title: string;
  kind: string;
  evidence_ids: string[];
  created_at: string;
}

export interface WorkspaceSource {
  source_id: string;
  kind: string;
  ref: string;
  title: string;
  as_of: string;
}

export interface WorkspaceThread {
  thread_id: string;
  mode: "chat_research" | "work";
  title: string;
  project_id?: string | null;
  messages: WorkspaceMessage[];
  outputs: WorkspaceOutput[];
  sources: WorkspaceSource[];
  approval_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface SkillDraftSummary {
  skill_id: string;
  name: string;
  version: string;
  status: string;
  draft_only: boolean;
  activated: boolean;
  scheduled: boolean;
  autonomy_ceiling: string;
  owner_actor_id: string;
  description?: string;
  triggers?: string[];
  guardrails?: string[];
  deterministic_checks?: string[];
  eval_cases?: { case_id: string; check: string }[];
  approval_policy?: Record<string, unknown>;
  requested_permissions?: string[];
  steps: { tool_name: string; kind: string; purpose?: string }[];
  provenance: Record<string, unknown>;
}

export interface PlannerTopic {
  id: string;
  label: string;
  description?: string;
  required?: string[];
  optional?: string[];
}

export interface PlannerAssessment {
  grade: string;
  subject: string;
  unit: string;
  name: string;
  published: boolean;
}

export interface PlannerMetric {
  id: string;
  title: string;
  definition: string;
  unit: string;
}

export interface PlannerCatalog {
  grades: string[];
  sections_by_grade: Record<string, string[]>;
  subjects_by_grade: Record<string, string[]>;
  assessments: PlannerAssessment[];
  max_week: number;
  topics: PlannerTopic[];
  metrics?: PlannerMetric[];
  examples: string[];
}

export interface InvestigationResultItem {
  kind: "artifact" | "refusal" | "school_records" | "policy";
  topic?: string | null;
  scope_summary: string;
  artifact?: InvestigationArtifact | null;
  refusal?: RefusalPayload | null;
  data?: Record<string, unknown> | null;
}

export interface PlannerMeta {
  provider?: string;
  model?: string | null;
  used_model?: string | null;
  tool_calls?: number;
  tool_names?: string[];
  steps?: number;
  elapsed_ms?: number;
  skill?: Record<string, unknown> | null;
}

export interface SkillValidationResult {
  case_id: string;
  check: string;
  passed: boolean;
  detail: string;
}

export interface SkillValidation {
  valid: boolean;
  errors: string[];
  warnings: string[];
  scan_findings: string[];
  eval_results: SkillValidationResult[];
  checksum: string;
}

export interface SkillSummary {
  skill_id: string;
  name: string;
  description: string;
  version: string;
  status: string;
  active: boolean;
  category: string;
  protected_core: boolean;
  autonomy_ceiling: string;
  slash_command: string;
  invoke_command: string;
  activate_command: string;
  info_command: string;
  ready_to_activate: boolean;
  validation: SkillValidation;
  rollback_available: boolean;
  updated_at: string;
}

export interface SkillCommandPayload {
  kind: string;
  command: string;
  message: string;
  mode: "ask" | "work";
  skills: SkillSummary[];
  skill?: SkillSummary | null;
  validation?: SkillValidation | null;
  request?: string;
  next_steps?: string[];
  refusal?: RefusalPayload | null;
  invoked?: boolean;
}

export interface ClarifyOptions {
  topics?: { id: string; label: string }[];
  grades?: string[];
  sections_by_grade?: Record<string, string[]>;
  subjects_by_grade?: Record<string, string[]>;
  assessments?: PlannerAssessment[];
  weeks?: number[];
}

export interface UniversalAnswer {
  status: "artifact" | "mixed" | "refusal" | "clarify";
  question: string;
  message: string;
  interpretation?: string;
  steps?: string[];
  results?: InvestigationResultItem[];
  refusal?: RefusalPayload | null;
  needs?: string[];
  options?: ClarifyOptions;
  follow_ups?: string[];
  planner?: PlannerMeta;
  skill_command?: SkillCommandPayload | null;
}

export interface InvestigationCapability {
  id: string;
  label: string;
  description: string;
  mode: string;
  available: boolean;
  domains?: string[];
}

export interface InvestigationAiCatalog extends PlannerCatalog {
  supported: boolean;
  ai_enabled: boolean;
  skills_enabled: boolean;
  policy_available?: boolean;
  capabilities: InvestigationCapability[];
}

export interface InvestigationOverride {
  topic?: string;
  grade?: string;
  subject?: string;
  section_label?: string;
  assessment_unit?: string;
  baseline_weeks?: [number, number];
  current_weeks?: [number, number];
}

export interface HistoryItem {
  role: "user" | "assistant";
  content: string;
}

export interface AskResponse {
  status: "answer" | "clarify" | "refusal";
  question: string;
  answer: string;
  message: string;
  results?: InvestigationResultItem[];
  refusal?: RefusalPayload | null;
  needs?: string[];
  options?: ClarifyOptions;
  follow_ups?: string[];
  planner?: PlannerMeta;
  skill_command?: SkillCommandPayload | null;
}

export interface WorkConnector {
  id: string;
  name: string;
  kind: string;
  destination: string;
  capabilities: string[];
  status: string;
  requires_named_human_approval: boolean;
  live_delivery: boolean;
  note: string;
}

export interface WorkActionType {
  id: string;
  label: string;
  channels: string[];
  autonomy: string;
}

export interface WorkConnectorsResponse {
  connectors: WorkConnector[];
  action_types: WorkActionType[];
  examples: string[];
}

export interface WorkAction {
  approval_id: string;
  action_type: string;
  label: string;
  title: string;
  rationale: string;
  channel: string;
  channel_label: string;
  destination: string;
  audience: string;
  subject: string;
  body: string;
  status: string;
  requires_named_human: boolean;
  evidence_count: number;
  linked_investigations: number[];
  preview_only: boolean;
}

export interface WorkQuestion {
  prompt: string;
  choices: string[];
}

export interface WorkResponse {
  status: "plan" | "clarify" | "refusal";
  goal: string;
  message: string;
  steps?: string[];
  actions?: WorkAction[];
  results?: InvestigationResultItem[];
  refusal?: RefusalPayload | null;
  suggestions?: string[];
  questions?: WorkQuestion[];
  follow_ups?: string[];
  planner?: PlannerMeta;
  skill_command?: SkillCommandPayload | null;
}

export interface ApprovalItem {
  approval_id: string;
  status: string;
  action_type: string;
  action_type_label: string;
  action_class: string;
  action_class_label: string;
  autonomy_level: string;
  autonomy_label: string;
  title: string;
  rationale: string;
  destination: string;
  destination_label: string;
  channel: string;
  channel_label: string;
  audience: string;
  subject: string;
  body: string;
  prepared_by: string;
  required_approver_roles: string[];
  created_at: string;
  expires_at: string;
  decided_at?: string | null;
  decision_reason?: string;
  evidence_count: number;
  linked_investigations: string[];
  risk_notes: string[];
  recommendation?: string;
  preview_only: boolean;
  deferred: boolean;
  origin: string;
  origin_label: string;
  why_this: string;
  evidence_ids?: string[];
  outcome?: string;
  outcome_label?: string;
  next_step?: string;
  rework_prompt?: string;
}

export interface ApprovalCounts {
  pending: number;
  deferred: number;
  approved: number;
  rejected: number;
}

export interface ApprovalsResponse {
  approvals: ApprovalItem[];
  counts: ApprovalCounts;
}

export interface ApprovalDecisionResponse extends ApprovalsResponse {
  approval: ApprovalItem;
  today?: TodayViewData;
}
