import { plainErrorMessage } from "../../api";
import {
  refusalHeadline,
  resolveLocale,
  type Locale,
} from "../../../i18n/i18n";
import {
  awT,
  formatCitationLine,
  formatWorkedFor,
  formatWorkedSteps,
  isBareCode,
  plainDateLabel,
  plainSourceKindLabel,
  plainTaskEventLabel,
  plainTaskStatusLabel,
  plainToolKindLabel,
  plainToolName,
} from "./copy";
import {
  normalizeMessage,
  normalizeOutput,
  normalizeSource,
} from "./api";
import type {
  AskWorkMode,
  AskWorkViewState,
  MessageSendResponse,
  RefusalNotice,
  RefusalPayload,
  SseEvent,
  WorkTask,
  WorkspaceCitation,
  WorkspaceMessage,
  WorkspaceThread,
} from "./types";

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function uniqueStrings(values: readonly string[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    if (typeof value !== "string") continue;
    const trimmed = value.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

function compareText(a: string, b: string): number {
  if (a < b) return -1;
  if (a > b) return 1;
  return 0;
}

export interface ProjectGroup {
  projectId: string | null;
  label: string;
  threads: WorkspaceThread[];
}

export function createInitialAskWorkState(
  actor: AskWorkViewState["actor"],
  locale: Locale,
  overrides: Partial<AskWorkViewState> = {},
): AskWorkViewState {
  const loc = resolveLocale(locale);
  return {
    actor,
    locale: loc,
    mode: "chat_research",
    threads: [],
    threadsState: "idle",
    threadsError: null,
    threadsRefreshKey: 0,
    activeThreadId: null,
    thread: null,
    threadState: "idle",
    threadError: null,
    durations: {},
    sseState: "idle",
    lastEventId: null,
    composer: "",
    sending: false,
    sendError: null,
    notice: null,
    refusal: null,
    uploads: [],
    stageWork: false,
    creatingThread: false,
    actionError: null,
    tasks: [],
    tasksState: "idle",
    tasksError: null,
    tasksRefreshKey: 0,
    ...overrides,
  };
}

export function modeLabel(mode: AskWorkMode, locale: Locale): string {
  return mode === "work" ? awT("threadModeWork", locale) : awT("threadModeChat", locale);
}

export function displayThreadTitle(
  thread: WorkspaceThread,
  locale: Locale,
): string {
  const trimmed = (thread.title ?? "").trim();
  if (trimmed && !isBareCode(trimmed)) return trimmed;
  return modeLabel(thread.mode, locale);
}

export function deriveProjects(
  threads: readonly WorkspaceThread[],
  locale: Locale,
): ProjectGroup[] {
  const loc = resolveLocale(locale);
  const byProject = new Map<string, WorkspaceThread[]>();
  for (const thread of threads) {
    const project = (thread.project_id ?? "").trim();
    const key = project || "";
    const list = byProject.get(key) ?? [];
    list.push(thread);
    byProject.set(key, list);
  }
  const groups: ProjectGroup[] = [];
  for (const [key, list] of byProject.entries()) {
    groups.push({
      projectId: key || null,
      label: key || awT("projectUnfiled", loc),
      threads: [...list].sort((a, b) => {
        const byTitle = compareText(a.title ?? "", b.title ?? "");
        return byTitle !== 0
          ? byTitle
          : compareText(a.thread_id, b.thread_id);
      }),
    });
  }
  groups.sort((a, b) => {
    const aUnfiled = a.projectId === null ? 1 : 0;
    const bUnfiled = b.projectId === null ? 1 : 0;
    if (aUnfiled !== bUnfiled) return aUnfiled - bUnfiled;
    return compareText(a.label, b.label);
  });
  return groups;
}

export function mergeThreadListThread(
  threads: readonly WorkspaceThread[],
  thread: WorkspaceThread,
): WorkspaceThread[] {
  const idx = threads.findIndex((item) => item.thread_id === thread.thread_id);
  if (idx === -1) return [...threads, thread];
  if (threads[idx] === thread) return [...threads];
  const next = [...threads];
  next[idx] = thread;
  return next;
}

export function mergeWorkTask(
  tasks: readonly WorkTask[],
  task: WorkTask,
): WorkTask[] {
  const idx = tasks.findIndex((item) => item.item_id === task.item_id);
  if (idx === -1) return [...tasks, task];
  const next = [...tasks];
  next[idx] = task;
  return next;
}

export function durationFromEvent(event: SseEvent): number | null {
  const data = asRecord(event.data);
  if (!data) return null;
  const candidates = [
    data.duration_ms,
    data.elapsed_ms,
    data.worked_ms,
    data.run_duration_ms,
  ];
  for (const value of candidates) {
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
      return value;
    }
  }
  return null;
}

export function messageDurationMs(
  message: WorkspaceMessage,
): number | null {
  const candidates = [
    message.duration_ms,
    message.elapsed_ms,
    message.worked_ms,
  ];
  for (const value of candidates) {
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
      return value;
    }
  }
  return null;
}

export function applySseEvent(
  thread: WorkspaceThread,
  event: SseEvent,
): WorkspaceThread {
  const data = asRecord(event.data);
  if (!data) return thread;
  const eventThreadId =
    typeof data.thread_id === "string" && data.thread_id.trim() !== ""
      ? data.thread_id
      : null;
  if (eventThreadId && eventThreadId !== thread.thread_id) return thread;

  if (event.event === "thread.created") {
    let changed = false;
    const next: WorkspaceThread = { ...thread };
    if (typeof data.title === "string" && data.title.trim() !== "") {
      if (next.title !== data.title) {
        next.title = data.title;
        changed = true;
      }
    }
    if (data.mode === "work" || data.mode === "chat_research") {
      if (next.mode !== data.mode) {
        next.mode = data.mode;
        changed = true;
      }
    }
    if (typeof data.project_id === "string") {
      const projectId = data.project_id.trim() || null;
      if (next.project_id !== projectId) {
        next.project_id = projectId;
        changed = true;
      }
    } else if (data.project_id === null && next.project_id !== null) {
      next.project_id = null;
      changed = true;
    }
    const space = asRecord(data.space);
    if (space) {
      next.space = space;
      changed = true;
    }
    return changed ? next : thread;
  }

  if (event.event === "message") {
    const message = normalizeMessage(data);
    if (!message || !message.message_id) return thread;
    if (thread.messages.some((item) => item.message_id === message.message_id)) {
      return thread;
    }
    const approvalIds = uniqueStrings([
      ...thread.approval_ids,
      ...(message.approval_ids ?? []),
    ]);
    return {
      ...thread,
      messages: [...thread.messages, message],
      approval_ids: approvalIds,
    };
  }

  if (event.event === "output") {
    const output = normalizeOutput(data);
    if (!output || !output.output_id) return thread;
    if (thread.outputs.some((item) => item.output_id === output.output_id)) {
      return thread;
    }
    return { ...thread, outputs: [...thread.outputs, output] };
  }

  if (event.event === "source") {
    const source = normalizeSource(data);
    if (!source || !source.source_id) return thread;
    if (thread.sources.some((item) => item.source_id === source.source_id)) {
      return thread;
    }
    return { ...thread, sources: [...thread.sources, source] };
  }

  return thread;
}

export function mergeThreadEvents(
  thread: WorkspaceThread,
  events: readonly SseEvent[],
): { thread: WorkspaceThread; lastEventId: string | null } {
  let next = thread;
  let lastEventId: string | null = null;
  for (const event of events) {
    next = applySseEvent(next, event);
    if (event.id) lastEventId = event.id;
  }
  return { thread: next, lastEventId };
}

export interface SourceView {
  key: string;
  title: string;
  meta: string;
  kindLabel: string;
}

function safeTitle(value: string, fallback: string): string {
  const trimmed = value.trim();
  if (!trimmed || isBareCode(trimmed)) return fallback;
  return trimmed;
}

export function buildSourceViews(
  thread: WorkspaceThread,
  locale: Locale,
): SourceView[] {
  const loc = resolveLocale(locale);
  const views: SourceView[] = [];
  const seen = new Set<string>();
  for (const source of thread.sources) {
    const kindLabel = plainSourceKindLabel(source.kind, loc);
    const title = safeTitle(source.title, awT("kindSource", loc));
    const key = source.source_id
      ? `source:${source.source_id}`
      : `source:${title}:${kindLabel}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const date = plainDateLabel(source.as_of);
    const meta = date ? `${awT("updatedOn", loc)} ${date}` : kindLabel;
    views.push({ key, title, meta, kindLabel });
  }
  for (const message of thread.messages) {
    for (const citation of message.citations ?? []) {
      const key = citationKey(citation);
      if (seen.has(key)) continue;
      seen.add(key);
      const rawSource = (citation.source ?? "").trim();
      const title =
        rawSource && !isBareCode(rawSource)
          ? rawSource
          : awT("citationFallback", loc);
      views.push({
        key,
        title,
        meta: formatCitationLine(citation, loc),
        kindLabel: awT("citationsLabel", loc),
      });
    }
  }
  return views;
}

function citationKey(citation: WorkspaceCitation): string {
  return [
    "citation",
    citation.source ?? "",
    citation.revision ?? "",
    citation.effective_date ?? "",
    citation.clause_id ?? "",
    citation.document_id ?? "",
    citation.snapshot_id ?? "",
  ].join("|");
}

export function countEvidence(thread: WorkspaceThread): number {
  const ids = new Set<string>();
  for (const message of thread.messages) {
    for (const id of message.evidence_ids ?? []) {
      if (id.trim()) ids.add(id.trim());
    }
  }
  for (const output of thread.outputs) {
    for (const id of output.evidence_ids ?? []) {
      if (id.trim()) ids.add(id.trim());
    }
  }
  return ids.size;
}

export function countMessageEvidence(message: WorkspaceMessage): number {
  return uniqueStrings(message.evidence_ids ?? []).length;
}

export function collectApprovalIds(thread: WorkspaceThread): string[] {
  const ids: string[] = [...thread.approval_ids];
  for (const message of thread.messages) {
    ids.push(...(message.approval_ids ?? []));
  }
  return uniqueStrings(ids);
}

export function messageAuthorLabel(
  role: string,
  locale: Locale,
): string {
  return role === "user"
    ? awT("authorYou", locale)
    : awT("authorAlan", locale);
}

export function traceSteps(
  message: WorkspaceMessage,
  locale: Locale,
): string[] {
  const loc = resolveLocale(locale);
  return (message.tool_trace ?? [])
    .filter((step) => (step.tool_name ?? "").trim() !== "" || (step.kind ?? "").trim() !== "")
    .map((step) => {
      const kind = plainToolKindLabel(step.kind, loc);
      const name = plainToolName(step.tool_name, loc);
      return `${kind} · ${name}`;
    });
}

export function traceSummary(
  message: WorkspaceMessage,
  durationMs: number | null,
  locale: Locale,
): string | null {
  const loc = resolveLocale(locale);
  const duration =
    typeof durationMs === "number" && Number.isFinite(durationMs)
      ? durationMs
      : messageDurationMs(message);
  const workedFor = formatWorkedFor(duration, loc);
  if (workedFor) return workedFor;
  const steps = traceSteps(message, loc);
  if (steps.length > 0) return formatWorkedSteps(steps.length, loc);
  return null;
}

export function buildRefusalNotice(
  code: string | null | undefined,
  message: string | null | undefined,
  missing: readonly string[] | null | undefined,
  nextSteps: readonly string[] | null | undefined,
  locale: Locale,
): RefusalNotice {
  const loc = resolveLocale(locale);
  const safeCode = (code ?? "").trim() || "UNKNOWN_ERROR";
  const headline = refusalHeadline(safeCode, loc);
  const rawMessage = (message ?? "").trim();
  let body = plainErrorMessage(safeCode, loc, rawMessage || undefined);
  if (body === headline || isBareCode(body)) body = "";
  const cleanList = (items: readonly string[] | null | undefined): string[] =>
    (items ?? [])
      .map((item) => (typeof item === "string" ? item.trim() : ""))
      .filter((item) => item !== "" && !isBareCode(item));
  return {
    code: safeCode,
    headline,
    body,
    missing: cleanList(missing),
    nextSteps: cleanList(nextSteps),
  };
}

export function refusalFromPayload(
  payload: RefusalPayload,
  locale: Locale,
): RefusalNotice {
  return buildRefusalNotice(
    payload.code,
    payload.message,
    payload.missing,
    payload.next_steps,
    locale,
  );
}

export function refusalFromResponse(
  response: MessageSendResponse | null | undefined,
  locale: Locale,
): RefusalNotice | null {
  if (!response) return null;
  const payload = response.refusal;
  if (!payload && response.status !== "refused") return null;
  return buildRefusalNotice(
    payload?.code,
    payload?.message ?? response.message,
    payload?.missing,
    payload?.next_steps,
    locale,
  );
}

export function latestTaskDecision(
  task: WorkTask,
  locale: Locale,
): string | null {
  const log = task.decision_log ?? [];
  if (log.length === 0) return null;
  const last = log[log.length - 1];
  const label = plainTaskEventLabel(last.event, locale);
  const note = (last.note ?? "").trim();
  if (note && !isBareCode(note)) return `${label} · ${note}`;
  return label;
}

export function taskProgressLine(task: WorkTask, locale: Locale): string {
  const status = plainTaskStatusLabel(task.status, locale);
  const steps = task.decision_log?.length ?? 0;
  if (steps <= 0) return status;
  return `${status} · ${steps} ${awT("taskRecordedSteps", locale)}`;
}

export function displayMessageContent(
  message: WorkspaceMessage,
  locale: Locale,
): string {
  const trimmed = (message.content ?? "").trim();
  if (!trimmed) return "";
  if (isBareCode(trimmed)) return plainErrorMessage(trimmed, locale);
  return message.content;
}
