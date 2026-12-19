import type { Locale } from "../../i18n";
import type { SessionActor } from "../../session";

export type { Locale, SessionActor };

export type AskWorkFetch = (
  input: string,
  init?: RequestInit,
) => Promise<Response>;

export type AskWorkMode = "chat_research" | "work";

export interface WorkspaceCitation {
  source?: string;
  revision?: string;
  effective_date?: string;
  document_id?: string;
  clause_id?: string;
  snapshot_id?: string;
}

export interface WorkspaceToolTrace {
  tool_name?: string;
  kind?: string;
  status?: string;
  detail?: string;
}

export interface WorkspaceMessage {
  message_id: string;
  role: "user" | "assistant" | string;
  content: string;
  citations?: WorkspaceCitation[];
  evidence_ids?: string[];
  approval_ids?: string[];
  tool_trace?: WorkspaceToolTrace[];
  follow_ups?: string[];
  created_at?: string;
  duration_ms?: number;
  elapsed_ms?: number;
  worked_ms?: number;
}

export interface WorkspaceOutput {
  output_id: string;
  title: string;
  kind?: string;
  evidence_ids?: string[];
  created_at?: string;
}

export interface WorkspaceSource {
  source_id: string;
  kind?: string;
  ref?: string;
  title: string;
  as_of?: string;
}

export interface WorkspaceThread {
  thread_id: string;
  mode: AskWorkMode;
  title: string;
  project_id?: string | null;
  space?: Record<string, unknown>;
  messages: WorkspaceMessage[];
  outputs: WorkspaceOutput[];
  sources: WorkspaceSource[];
  approval_ids: string[];
  created_at?: string;
  updated_at?: string;
}

export interface WorkspaceThreadList {
  threads: WorkspaceThread[];
  count: number;
}

export interface CreateThreadInput {
  mode: AskWorkMode;
  title?: string;
  project_id?: string;
  space?: Record<string, unknown>;
}

export interface RefusalPayload {
  status?: string;
  code?: string;
  message?: string;
  missing?: string[];
  next_steps?: string[];
  audit_id?: string | null;
}

export interface MessageSendResponse {
  thread: WorkspaceThread;
  assistant_message_id?: string;
  status?: string;
  refusal?: RefusalPayload;
  message?: string;
  staged_work?: WorkTask;
}

export interface DecisionLogEntry {
  sequence?: number;
  at?: string;
  actor_id?: string;
  event?: string;
  note?: string;
  approval_id?: string | null;
  outbox_id?: string | null;
  outcome_ref?: string | null;
}

export interface WorkTask {
  item_id: string;
  title: string;
  source?: string;
  owner_id?: string;
  status?: string;
  due_at?: string | null;
  evidence_refs?: string[];
  approval_id?: string | null;
  requires_gate?: boolean;
  created_at?: string;
  updated_at?: string;
  decision_log?: DecisionLogEntry[];
  group_id?: string;
  school_id?: string;
}

export interface WorkTaskListResponse {
  tasks: WorkTask[];
  count?: number;
}

export interface CreateWorkTaskInput {
  title: string;
  source?: string;
  note?: string;
  thread_id?: string;
  owner_id?: string;
  due_at?: string;
  evidence_refs?: string[];
}

export interface HandoffWorkTaskInput {
  to_owner_id: string;
  reason: string;
}

export interface UploadFileLike {
  name: string;
  size: number;
  type: string;
}

export type UploadStatusCode =
  | "READY"
  | "EMPTY"
  | "TOO_LARGE"
  | "UNSUPPORTED_TYPE";

export interface UploadValidation {
  ok: boolean;
  code: UploadStatusCode;
  name: string;
  sizeLabel: string;
  kindLabel: string;
  message: string;
  piiWarning: string;
}

export interface RefusalNotice {
  code: string;
  headline: string;
  body: string;
  missing: string[];
  nextSteps: string[];
}

export interface SseEvent {
  id: string;
  event: string;
  data: unknown;
}

export interface EventStreamHandlers {
  onEvent: (event: SseEvent) => void;
  onOpen?: () => void;
  onError?: (error: unknown) => void;
  onClose?: () => void;
}

export interface EventStreamConnection {
  close: () => void;
}

export interface EventSourceOptions {
  lastEventId: string | null;
  headers: Record<string, string>;
  handlers: EventStreamHandlers;
}

export type EventSourceFactory = (
  url: string,
  options: EventSourceOptions,
) => EventStreamConnection;

export type LoadState = "idle" | "loading" | "ready" | "error";

export type SseState =
  | "idle"
  | "connecting"
  | "open"
  | "synced"
  | "reconnecting"
  | "closed";

export interface AskWorkViewState {
  actor: SessionActor;
  locale: Locale;
  mode: AskWorkMode;
  threads: WorkspaceThread[];
  threadsState: LoadState;
  threadsError: unknown;
  threadsRefreshKey: number;
  activeThreadId: string | null;
  thread: WorkspaceThread | null;
  threadState: LoadState;
  threadError: unknown;
  durations: Record<string, number>;
  sseState: SseState;
  lastEventId: string | null;
  composer: string;
  sending: boolean;
  sendError: unknown;
  notice: string | null;
  refusal: RefusalNotice | null;
  uploads: UploadValidation[];
  stageWork: boolean;
  creatingThread: boolean;
  actionError: unknown;
  tasks: WorkTask[];
  tasksState: LoadState;
  tasksError: unknown;
  tasksRefreshKey: number;
}
