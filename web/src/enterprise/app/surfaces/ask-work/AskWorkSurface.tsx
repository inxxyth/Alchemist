import { useEffect, useRef, useState } from "react";

import { roleLabel } from "../../i18n";
import { direction } from "../../../i18n/i18n";
import {
  awT,
  formatCitationLine,
  isBareCode,
  liveStateLabel,
  plainErrorText,
  plainOutputKindLabel,
  plainTaskStatusLabel,
  sendFailureText,
  taskOwnerLabel,
} from "./copy";
import { AskWorkApiError, createAskWorkApi, type AskWorkApi } from "./api";
import {
  SSE_RECONNECT_ATTEMPTS,
  SSE_RECONNECT_DELAY_MS,
  connectThreadEvents,
} from "./sse";
import {
  applySseEvent,
  buildSourceViews,
  countEvidence,
  countMessageEvidence,
  createInitialAskWorkState,
  deriveProjects,
  displayMessageContent,
  displayThreadTitle,
  durationFromEvent,
  latestTaskDecision,
  mergeThreadListThread,
  mergeWorkTask,
  messageAuthorLabel,
  modeLabel,
  refusalFromResponse,
  taskProgressLine,
  traceSteps,
  traceSummary,
} from "./state";
import {
  UPLOAD_ACCEPT,
  uploadAvailabilityMessage,
  validateUploads,
} from "./upload";
import type {
  AskWorkFetch,
  AskWorkMode,
  AskWorkViewState,
  EventSourceFactory,
  EventStreamConnection,
  Locale,
  SessionActor,
  UploadFileLike,
  WorkTask,
  WorkspaceMessage,
  WorkspaceThread,
} from "./types";

export interface AskWorkSurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: AskWorkFetch;
  baseUrl?: string;
  readCsrf?: () => string | null;
  eventSourceFactory?: EventSourceFactory;
}

export interface AskWorkActions {
  onModeChange: (mode: AskWorkMode) => void;
  onSelectThread: (threadId: string) => void;
  onRefreshThreads: () => void;
  onRetryThread: () => void;
  onCreateThread: (title: string, projectId: string) => void;
  onComposerChange: (value: string) => void;
  onStageWorkChange: (checked: boolean) => void;
  onSend: () => void;
  onDismissRefusal: () => void;
  onFollowUp: (text: string) => void;
  onFilesPicked: (files: UploadFileLike[]) => void;
  onClearUploads: () => void;
  onCreateTask: (title: string, note: string) => void;
  onHandoffTask: (taskId: string, toOwnerId: string, reason: string) => void;
  onRetryTasks: () => void;
}

const NOOP_ACTIONS: AskWorkActions = {
  onModeChange: () => {},
  onSelectThread: () => {},
  onRefreshThreads: () => {},
  onRetryThread: () => {},
  onCreateThread: () => {},
  onComposerChange: () => {},
  onStageWorkChange: () => {},
  onSend: () => {},
  onDismissRefusal: () => {},
  onFollowUp: () => {},
  onFilesPicked: () => {},
  onClearUploads: () => {},
  onCreateTask: () => {},
  onHandoffTask: () => {},
  onRetryTasks: () => {},
};

function safePanelTitle(
  value: string | undefined,
  fallback: string,
): string {
  const trimmed = (value ?? "").trim();
  if (!trimmed || isBareCode(trimmed)) return fallback;
  return trimmed;
}

function ApprovalCard({
  approvalId,
  locale,
}: {
  approvalId: string;
  locale: Locale;
}) {
  return (
    <div
      className="alan-askwork-approval"
      data-approval-id={approvalId}
      data-readonly="true"
      role="note"
    >
      <p className="alan-askwork-approval-title">
        {awT("readOnlyApprovalTitle", locale)}
      </p>
      <p className="alan-askwork-approval-body">
        {awT("readOnlyApprovalBody", locale)}
      </p>
      <p className="alan-askwork-meta">
        {awT("approvalReference", locale)}: {approvalId}
      </p>
    </div>
  );
}

function MessageItem({
  message,
  durationMs,
  locale,
  onFollowUp,
}: {
  message: WorkspaceMessage;
  durationMs: number | null;
  locale: Locale;
  onFollowUp: (text: string) => void;
}) {
  const isUser = message.role === "user";
  const author = messageAuthorLabel(message.role, locale);
  const content = displayMessageContent(message, locale);
  const citations = message.citations ?? [];
  const steps = traceSteps(message, locale);
  const summary = isUser ? null : traceSummary(message, durationMs, locale);
  const approvals = message.approval_ids ?? [];
  const followUps = message.follow_ups ?? [];
  const evidenceCount = countMessageEvidence(message);

  return (
    <li
      className={
        isUser
          ? "alan-askwork-message alan-askwork-message-user"
          : "alan-askwork-message alan-askwork-message-assistant"
      }
      data-message-id={message.message_id}
      data-role={isUser ? "user" : "assistant"}
    >
      <div className="alan-askwork-message-head">
        <span className="alan-askwork-author">{author}</span>
      </div>
      {content ? (
        <p className="alan-askwork-message-text">{content}</p>
      ) : null}
      {evidenceCount > 0 ? (
        <p className="alan-askwork-meta">
          {awT("evidenceCount", locale)}: {evidenceCount}
        </p>
      ) : null}
      {citations.length > 0 ? (
        <div className="alan-askwork-citations">
          <h3 className="alan-askwork-subhead">
            {awT("citationsLabel", locale)}
          </h3>
          <ul className="alan-askwork-citation-list">
            {citations.map((citation, index) => (
              <li key={`${message.message_id}-citation-${index}`}>
                {formatCitationLine(citation, locale)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {steps.length > 0 || summary ? (
        <details className="alan-askwork-trace" data-worked-for={summary ?? ""}>
          <summary>{summary ?? awT("toolTraceTitle", locale)}</summary>
          {steps.length > 0 ? (
            <ul className="alan-askwork-trace-steps">
              {steps.map((step, index) => (
                <li key={`${message.message_id}-step-${index}`}>{step}</li>
              ))}
            </ul>
          ) : (
            <p className="alan-askwork-meta">{awT("toolTraceNone", locale)}</p>
          )}
        </details>
      ) : null}
      {approvals.map((approvalId) => (
        <ApprovalCard
          key={`${message.message_id}-${approvalId}`}
          approvalId={approvalId}
          locale={locale}
        />
      ))}
      {followUps.length > 0 ? (
        <div className="alan-askwork-followups">
          <h3 className="alan-askwork-subhead">
            {awT("suggestionLabel", locale)}
          </h3>
          <ul className="alan-askwork-followup-list">
            {followUps.map((text, index) => (
              <li key={`${message.message_id}-followup-${index}`}>
                <button
                  type="button"
                  className="alan-askwork-suggestion"
                  onClick={() => onFollowUp(text)}
                >
                  {text}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </li>
  );
}

function TaskItem({
  task,
  index,
  actorId,
  locale,
  onHandoff,
}: {
  task: WorkTask;
  index: number;
  actorId: string;
  locale: Locale;
  onHandoff: (taskId: string, toOwnerId: string, reason: string) => void;
}) {
  const statusLabel = plainTaskStatusLabel(task.status, locale);
  const progress = taskProgressLine(task, locale);
  const last = latestTaskDecision(task, locale);
  const owner = taskOwnerLabel(task.owner_id, actorId, locale);
  const title = safePanelTitle(task.title, awT("kindTask", locale));
  return (
    <li
      className="alan-askwork-task"
      data-task-id={task.item_id}
      data-task-status={task.status ?? ""}
    >
      <div className="alan-askwork-task-head">
        <strong className="alan-askwork-task-title">{title}</strong>
        <span className="alan-askwork-task-status">{statusLabel}</span>
      </div>
      <p className="alan-askwork-meta">
        {awT("taskProgress", locale)}: {progress} · {owner}
      </p>
      <p className="alan-askwork-meta">
        {last
          ? `${awT("taskLastStep", locale)}: ${last}`
          : awT("taskNoSteps", locale)}
      </p>
      <details className="alan-askwork-handoff">
        <summary>{awT("handoffSummary", locale)}</summary>
        <form
          className="alan-askwork-handoff-form"
          onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            onHandoff(
              task.item_id,
              String(form.get("to_owner_id") ?? ""),
              String(form.get("reason") ?? ""),
            );
          }}
        >
          <label htmlFor={`alan-askwork-handoff-to-${index}`}>
            {awT("handoffTo", locale)}
          </label>
          <input
            id={`alan-askwork-handoff-to-${index}`}
            name="to_owner_id"
            type="text"
            placeholder={awT("handoffToPlaceholder", locale)}
          />
          <label htmlFor={`alan-askwork-handoff-reason-${index}`}>
            {awT("handoffReason", locale)}
          </label>
          <input
            id={`alan-askwork-handoff-reason-${index}`}
            name="reason"
            type="text"
            placeholder={awT("handoffReasonPlaceholder", locale)}
          />
          <button type="submit" className="alan-askwork-secondary">
            {awT("handoffButton", locale)}
          </button>
          <p className="alan-askwork-hint">{awT("handoffHint", locale)}</p>
        </form>
      </details>
    </li>
  );
}

export function AskWorkView({
  state,
  actions,
}: {
  state: AskWorkViewState;
  actions?: Partial<AskWorkActions>;
}) {
  const act: AskWorkActions = { ...NOOP_ACTIONS, ...actions };
  const { locale, actor, mode } = state;
  const dir = direction(locale);
  const projects = deriveProjects(state.threads, locale);
  const sourceViews = state.thread
    ? buildSourceViews(state.thread, locale)
    : [];
  const composerHint = state.composer.trimStart().startsWith("/")
    ? { kind: "slash", text: awT("composerHintSlash", locale) }
    : state.composer.includes("@")
      ? { kind: "mention", text: awT("composerHintMention", locale) }
      : { kind: "base", text: awT("composerHintBase", locale) };
  const thread = state.thread;
  const threadLoading =
    state.activeThreadId !== null &&
    (state.threadState === "idle" || state.threadState === "loading");
  const roleName = roleLabel(actor.roles[0], locale);

  return (
    <section
      className="alan-askwork"
      lang={locale}
      dir={dir}
      data-locale={locale}
      data-dir={dir}
      data-mode={mode}
      data-threads-state={state.threadsState}
      data-thread-state={state.threadState}
      data-sse-state={state.sseState}
      aria-labelledby="alan-askwork-title"
    >
      <header className="alan-askwork-head">
        <div className="alan-askwork-head-main">
          <p className="alan-askwork-eyebrow">{awT("eyebrow", locale)}</p>
          <h1 id="alan-askwork-title" className="alan-askwork-title">
            {awT("title", locale)}
          </h1>
          <p className="alan-askwork-intro">{awT("intro", locale)}</p>
          <p className="alan-askwork-meta" data-role="session-role">
            {awT("signedInRole", locale)}: {roleName}
          </p>
        </div>
        <div className="alan-askwork-head-actions">
          <span className="alan-askwork-badge">
            {awT("readOnlyBadge", locale)}
          </span>
          <div
            className="alan-askwork-mode"
            role="group"
            aria-label={awT("modeGroupLabel", locale)}
          >
            <button
              type="button"
              className="alan-askwork-mode-button"
              aria-pressed={mode === "chat_research"}
              data-mode-option="chat_research"
              onClick={() => act.onModeChange("chat_research")}
            >
              {awT("modeChat", locale)}
            </button>
            <button
              type="button"
              className="alan-askwork-mode-button"
              aria-pressed={mode === "work"}
              data-mode-option="work"
              onClick={() => act.onModeChange("work")}
            >
              {awT("modeWork", locale)}
            </button>
          </div>
          <p className="alan-askwork-mode-hint">
            {mode === "work"
              ? awT("modeWorkHint", locale)
              : awT("modeChatHint", locale)}
          </p>
        </div>
      </header>

      <div className="alan-askwork-grid">
        <aside
          className="alan-askwork-sidebar"
          aria-label={awT("historyLabel", locale)}
        >
          <section className="alan-askwork-sidebar-section">
            <h2 className="alan-askwork-section-title">
              {awT("projectsHeading", locale)}
            </h2>
            {state.threadsState === "idle" ||
            state.threadsState === "loading" ? (
              <p
                className="alan-askwork-state"
                role="status"
                aria-live="polite"
                data-state="loading"
              >
                {awT("threadsLoading", locale)}
              </p>
            ) : state.threadsState === "error" ? (
              <div
                className="alan-askwork-alert"
                role="alert"
                data-state="error"
              >
                <p>{plainErrorText(state.threadsError, locale)}</p>
                <button
                  type="button"
                  className="alan-askwork-secondary"
                  onClick={() => act.onRefreshThreads()}
                >
                  {awT("retry", locale)}
                </button>
              </div>
            ) : projects.length === 0 ? (
              <p className="alan-askwork-state" data-state="empty">
                {awT("threadsEmpty", locale)}
              </p>
            ) : (
              <div className="alan-askwork-projects">
                {projects.map((group) => (
                  <section
                    key={group.projectId ?? "__unfiled__"}
                    className="alan-askwork-project"
                    data-project-id={group.projectId ?? ""}
                  >
                    <h3 className="alan-askwork-project-title">
                      {group.label}{" "}
                      <span className="alan-askwork-count">
                        ({group.threads.length} {awT("projectThreadCount", locale)})
                      </span>
                    </h3>
                    <ul className="alan-askwork-thread-list">
                      {group.threads.map((item) => {
                        const active = item.thread_id === state.activeThreadId;
                        return (
                          <li key={item.thread_id}>
                            <button
                              type="button"
                              className="alan-askwork-thread-button"
                              aria-current={active ? "true" : undefined}
                              data-thread-id={item.thread_id}
                              data-thread-mode={item.mode}
                              onClick={() => act.onSelectThread(item.thread_id)}
                            >
                              <span className="alan-askwork-thread-title">
                                {displayThreadTitle(item, locale)}
                              </span>
                              <span className="alan-askwork-thread-meta">
                                {modeLabel(item.mode, locale)}
                              </span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                ))}
              </div>
            )}
          </section>

          <form
            className="alan-askwork-new-thread"
            onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              act.onCreateThread(
                String(form.get("title") ?? ""),
                String(form.get("project") ?? ""),
              );
            }}
          >
            <h2 className="alan-askwork-section-title">
              {awT("newThreadButton", locale)}
            </h2>
            <label htmlFor="alan-askwork-new-title">
              {awT("newThreadTitle", locale)}
            </label>
            <input
              id="alan-askwork-new-title"
              name="title"
              type="text"
              placeholder={awT("newThreadTitlePlaceholder", locale)}
              disabled={state.creatingThread}
            />
            <label htmlFor="alan-askwork-new-project">
              {awT("newThreadProject", locale)}
            </label>
            <input
              id="alan-askwork-new-project"
              name="project"
              type="text"
              placeholder={awT("newThreadProjectPlaceholder", locale)}
              disabled={state.creatingThread}
            />
            <button
              type="submit"
              className="alan-askwork-primary"
              disabled={state.creatingThread}
            >
              {state.creatingThread
                ? awT("creatingThread", locale)
                : awT("newThreadButton", locale)}
            </button>
          </form>
        </aside>

        <div className="alan-askwork-center">
          <div className="alan-askwork-thread-head">
            <div>
              <h2 className="alan-askwork-thread-title" data-role="thread-title">
                {thread
                  ? displayThreadTitle(thread, locale)
                  : modeLabel(mode, locale)}
              </h2>
              <p className="alan-askwork-thread-sub">
                {modeLabel(thread ? thread.mode : mode, locale)}
                {thread?.project_id ? ` · ${thread.project_id}` : ""}
              </p>
            </div>
            <span
              className="alan-askwork-live"
              role="status"
              aria-live="polite"
              aria-label={awT("liveStatusLabel", locale)}
              data-sse-state={state.sseState}
            >
              {liveStateLabel(state.sseState, locale)}
            </span>
          </div>

          {state.actionError ? (
            <div
              className="alan-askwork-alert"
              role="alert"
              data-state="action-error"
            >
              <p>{plainErrorText(state.actionError, locale)}</p>
            </div>
          ) : null}

          {threadLoading ? (
            <p
              className="alan-askwork-state"
              role="status"
              aria-live="polite"
              data-state="loading"
            >
              {awT("threadLoading", locale)}
            </p>
          ) : state.threadState === "error" ? (
            <div className="alan-askwork-alert" role="alert" data-state="error">
              <p>{plainErrorText(state.threadError, locale)}</p>
              <button
                type="button"
                className="alan-askwork-secondary"
                onClick={() => act.onRetryThread()}
              >
                {awT("retry", locale)}
              </button>
            </div>
          ) : !thread ? (
            <div className="alan-askwork-empty-thread" data-state="empty">
              <h3>{awT("threadEmptyTitle", locale)}</h3>
              <p>{awT("threadEmptyBody", locale)}</p>
            </div>
          ) : (
            <ol
              className="alan-askwork-messages"
              aria-label={awT("messagesLabel", locale)}
            >
              {thread.messages.length === 0 ? (
                <li className="alan-askwork-messages-empty">
                  {awT("noMessages", locale)}
                </li>
              ) : null}
              {thread.messages.map((message) => (
                <MessageItem
                  key={message.message_id || `message-${message.created_at ?? ""}`}
                  message={message}
                  durationMs={state.durations[message.message_id] ?? null}
                  locale={locale}
                  onFollowUp={(text) => act.onFollowUp(text)}
                />
              ))}
            </ol>
          )}

          {state.refusal ? (
            <div
              className="alan-askwork-refusal"
              role="alert"
              data-state="refusal"
              data-refusal-code={state.refusal.code}
            >
              <h3 className="alan-askwork-refusal-title">
                {state.refusal.headline}
              </h3>
              {state.refusal.body ? (
                <p className="alan-askwork-refusal-body">
                  {state.refusal.body}
                </p>
              ) : null}
              {state.refusal.missing.length > 0 ? (
                <div className="alan-askwork-refusal-list">
                  <h4>{awT("refusalMissing", locale)}</h4>
                  <ul>
                    {state.refusal.missing.map((item, index) => (
                      <li key={`missing-${index}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {state.refusal.nextSteps.length > 0 ? (
                <div className="alan-askwork-refusal-list">
                  <h4>{awT("refusalNextSteps", locale)}</h4>
                  <ul>
                    {state.refusal.nextSteps.map((item, index) => (
                      <li key={`next-${index}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <button
                type="button"
                className="alan-askwork-secondary"
                onClick={() => act.onDismissRefusal()}
              >
                {awT("refusalDismiss", locale)}
              </button>
            </div>
          ) : null}

          {state.sendError !== null && state.sendError !== undefined ? (
            <div
              className="alan-askwork-alert"
              role="alert"
              data-state="send-error"
            >
              <p>{sendFailureText(state.sendError, locale)}</p>
            </div>
          ) : null}

          {state.notice ? (
            <p className="alan-askwork-notice" role="status">
              {state.notice}
            </p>
          ) : null}

          <form
            className="alan-askwork-composer"
            onSubmit={(event) => {
              event.preventDefault();
              act.onSend();
            }}
          >
            <label
              htmlFor="alan-askwork-input"
              className="alan-askwork-label"
            >
              {awT("composerLabel", locale)}
            </label>
            <textarea
              id="alan-askwork-input"
              name="message"
              className="alan-askwork-textarea"
              rows={3}
              value={state.composer}
              placeholder={awT("composerPlaceholder", locale)}
              onChange={(event) => act.onComposerChange(event.target.value)}
              disabled={state.sending || threadLoading}
            />
            <p className="alan-askwork-hint" data-hint={composerHint.kind}>
              {composerHint.text}
            </p>
            {state.composer.length > 8000 ? (
              <p className="alan-askwork-error" role="alert">
                {awT("composerTooLong", locale)}
              </p>
            ) : null}
            {mode === "work" ? (
              <div className="alan-askwork-stage">
                <label className="alan-askwork-checkbox">
                  <input
                    type="checkbox"
                    checked={state.stageWork}
                    onChange={(event) =>
                      act.onStageWorkChange(event.target.checked)
                    }
                    disabled={state.sending}
                  />
                  <span>{awT("stageWorkLabel", locale)}</span>
                </label>
                <p className="alan-askwork-hint">
                  {awT("stageWorkHint", locale)}
                </p>
              </div>
            ) : null}
            <div className="alan-askwork-composer-actions">
              <button
                type="submit"
                className="alan-askwork-primary"
                disabled={
                  state.sending ||
                  threadLoading ||
                  state.composer.trim() === ""
                }
                aria-busy={state.sending ? "true" : undefined}
              >
                {state.sending
                  ? awT("sendingButton", locale)
                  : awT("sendButton", locale)}
              </button>
            </div>
          </form>

          <section
            className="alan-askwork-uploads"
            aria-labelledby="alan-askwork-upload-label"
          >
            <label
              id="alan-askwork-upload-label"
              htmlFor="alan-askwork-upload"
              className="alan-askwork-label"
            >
              {awT("uploadLabel", locale)}
            </label>
            <input
              id="alan-askwork-upload"
              className="alan-askwork-file-input"
              type="file"
              multiple
              accept={UPLOAD_ACCEPT}
              onChange={(event) => {
                const input = event.currentTarget;
                const picked: UploadFileLike[] = input.files
                  ? Array.from(input.files).map((file) => ({
                      name: file.name,
                      size: file.size,
                      type: file.type,
                    }))
                  : [];
                act.onFilesPicked(picked);
              }}
            />
            <p className="alan-askwork-hint">{awT("uploadHint", locale)}</p>
            <p
              className="alan-askwork-warning"
              data-upload-pii="warning"
              role="note"
            >
              {awT("uploadPiiWarning", locale)}
            </p>
            <p
              className="alan-askwork-notice"
              data-upload-available="false"
            >
              {uploadAvailabilityMessage(locale)}
            </p>
            {state.uploads.length > 0 ? (
              <div className="alan-askwork-upload-preview">
                <div className="alan-askwork-upload-head">
                  <h3 className="alan-askwork-subhead">
                    {awT("uploadsLabel", locale)}
                  </h3>
                  <button
                    type="button"
                    className="alan-askwork-secondary"
                    onClick={() => act.onClearUploads()}
                  >
                    {awT("uploadClear", locale)}
                  </button>
                </div>
                <ul className="alan-askwork-upload-list">
                  {state.uploads.map((upload, index) => (
                    <li
                      key={`${index}-${upload.name}`}
                      data-upload-status={upload.code}
                      data-upload-ok={upload.ok ? "true" : "false"}
                    >
                      <span className="alan-askwork-upload-name">
                        {upload.name}
                      </span>
                      <span className="alan-askwork-meta">
                        {upload.kindLabel} · {upload.sizeLabel}
                      </span>
                      <span className="alan-askwork-upload-message">
                        {upload.message}
                      </span>
                      <span className="alan-askwork-meta">
                        {upload.piiWarning}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="alan-askwork-hint" data-upload-status="none">
                {awT("uploadNoFiles", locale)}
              </p>
            )}
          </section>
        </div>

        <aside
          className="alan-askwork-panel"
          aria-label={awT("panelLabel", locale)}
        >
          <section
            className="alan-askwork-panel-section"
            aria-labelledby="alan-askwork-outputs-title"
          >
            <h2
              id="alan-askwork-outputs-title"
              className="alan-askwork-panel-title"
            >
              {awT("outputsTitle", locale)}
            </h2>
            {thread && thread.outputs.length > 0 ? (
              <ul className="alan-askwork-output-list">
                {thread.outputs.map((output) => {
                  const kind = plainOutputKindLabel(output.kind, locale);
                  const title = safePanelTitle(
                    output.title,
                    awT("kindOutput", locale),
                  );
                  return (
                    <li key={output.output_id} data-output-id={output.output_id}>
                      <span className="alan-askwork-kind">{kind}</span>
                      <strong>{title}</strong>
                      {output.created_at ? (
                        <span className="alan-askwork-meta">
                          {awT("createdOn", locale)}:{" "}
                          {output.created_at.slice(0, 10)}
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="alan-askwork-empty" data-state="empty">
                {awT("outputsEmpty", locale)}
              </p>
            )}
          </section>

          <section
            className="alan-askwork-panel-section"
            aria-labelledby="alan-askwork-sources-title"
          >
            <h2
              id="alan-askwork-sources-title"
              className="alan-askwork-panel-title"
            >
              {awT("sourcesTitle", locale)}
            </h2>
            {thread ? (
              <p className="alan-askwork-meta">
                {awT("evidenceRefs", locale)}: {countEvidence(thread)}
              </p>
            ) : null}
            {sourceViews.length > 0 ? (
              <ul className="alan-askwork-source-list">
                {sourceViews.map((view) => (
                  <li key={view.key} data-source-key={view.key}>
                    <span className="alan-askwork-kind">
                      {view.kindLabel}
                    </span>
                    <strong>{view.title}</strong>
                    <span className="alan-askwork-meta">{view.meta}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="alan-askwork-empty" data-state="empty">
                {awT("sourcesEmpty", locale)}
              </p>
            )}
            {thread && thread.approval_ids.length > 0 ? (
              <div className="alan-askwork-approvals">
                {thread.approval_ids.map((approvalId) => (
                  <ApprovalCard
                    key={approvalId}
                    approvalId={approvalId}
                    locale={locale}
                  />
                ))}
              </div>
            ) : null}
          </section>

          <section
            className="alan-askwork-panel-section alan-askwork-tasks"
            aria-labelledby="alan-askwork-tasks-title"
          >
            <h2
              id="alan-askwork-tasks-title"
              className="alan-askwork-panel-title"
            >
              {awT("workTasksTitle", locale)}
            </h2>
            {mode !== "work" ? (
              <p className="alan-askwork-empty" data-state="empty">
                {awT("workModeOnly", locale)}
              </p>
            ) : (
              <>
                {state.tasksState === "idle" ||
                state.tasksState === "loading" ? (
                  <p
                    className="alan-askwork-state"
                    role="status"
                    aria-live="polite"
                    data-state="loading"
                  >
                    {awT("workTasksLoading", locale)}
                  </p>
                ) : state.tasksState === "error" ? (
                  <div
                    className="alan-askwork-alert"
                    role="alert"
                    data-state="error"
                  >
                    <p>{plainErrorText(state.tasksError, locale)}</p>
                    <button
                      type="button"
                      className="alan-askwork-secondary"
                      onClick={() => act.onRetryTasks()}
                    >
                      {awT("retry", locale)}
                    </button>
                  </div>
                ) : state.tasks.length === 0 ? (
                  <p className="alan-askwork-empty" data-state="empty">
                    {awT("workTasksEmpty", locale)}
                  </p>
                ) : (
                  <ul className="alan-askwork-task-list">
                    {state.tasks.map((task, index) => (
                      <TaskItem
                        key={task.item_id}
                        task={task}
                        index={index}
                        actorId={actor.actorId}
                        locale={locale}
                        onHandoff={(taskId, toOwnerId, reason) =>
                          act.onHandoffTask(taskId, toOwnerId, reason)
                        }
                      />
                    ))}
                  </ul>
                )}
                <form
                  className="alan-askwork-task-create"
                  onSubmit={(event) => {
                    event.preventDefault();
                    const form = new FormData(event.currentTarget);
                    act.onCreateTask(
                      String(form.get("title") ?? ""),
                      String(form.get("note") ?? ""),
                    );
                  }}
                >
                  <label htmlFor="alan-askwork-task-title">
                    {awT("workTaskTitleLabel", locale)}
                  </label>
                  <input
                    id="alan-askwork-task-title"
                    name="title"
                    type="text"
                  />
                  <label htmlFor="alan-askwork-task-note">
                    {awT("workTaskNoteLabel", locale)}
                  </label>
                  <input id="alan-askwork-task-note" name="note" type="text" />
                  <button type="submit" className="alan-askwork-secondary">
                    {awT("workTaskCreate", locale)}
                  </button>
                  <p className="alan-askwork-hint">
                    {awT("workTaskCreateHint", locale)}
                  </p>
                </form>
              </>
            )}
          </section>
        </aside>
      </div>
    </section>
  );
}

function collectDurations(thread: WorkspaceThread): Record<string, number> {
  const durations: Record<string, number> = {};
  for (const message of thread.messages) {
    if (!message.message_id) continue;
    for (const candidate of [
      message.duration_ms,
      message.elapsed_ms,
      message.worked_ms,
    ]) {
      if (typeof candidate === "number" && Number.isFinite(candidate)) {
        durations[message.message_id] = candidate;
        break;
      }
    }
  }
  return durations;
}

export function AskWorkSurface(props: AskWorkSurfaceProps) {
  const { actor, locale, fetchImpl, baseUrl, readCsrf, eventSourceFactory } =
    props;
  const [api] = useState<AskWorkApi>(() =>
    createAskWorkApi({ baseUrl, fetchImpl, readCsrf }),
  );
  const [state, setState] = useState<AskWorkViewState>(() =>
    createInitialAskWorkState(actor, locale),
  );
  const [threadReload, setThreadReload] = useState(0);
  const lastEventIdRef = useRef<string | null>(null);
  const lastEventIdsByThread = useRef<Map<string, string>>(new Map());

  useEffect(() => {
    setState((prev) => {
      if (prev.actor === actor && prev.locale === locale) return prev;
      return { ...prev, actor, locale };
    });
  }, [actor, locale]);

  useEffect(() => {
    let cancelled = false;
    setState((prev) => ({ ...prev, threadsState: "loading", threadsError: null }));
    api
      .listThreads()
      .then((threads) => {
        if (cancelled) return;
        setState((prev) => ({
          ...prev,
          threads,
          threadsState: "ready",
          threadsError: null,
        }));
      })
      .catch((error) => {
        if (cancelled) return;
        setState((prev) => ({
          ...prev,
          threadsState: "error",
          threadsError: error,
        }));
      });
    return () => {
      cancelled = true;
    };
  }, [api, state.threadsRefreshKey]);

  useEffect(() => {
    const threadId = state.activeThreadId;
    if (!threadId) {
      setState((prev) => {
        if (
          prev.thread === null &&
          prev.threadState === "idle" &&
          prev.threadError === null
        ) {
          return prev;
        }
        return {
          ...prev,
          thread: null,
          threadState: "idle",
          threadError: null,
        };
      });
      return;
    }
    let cancelled = false;
    setState((prev) => ({
      ...prev,
      threadState: "loading",
      threadError: null,
      refusal: null,
      sendError: null,
      notice: null,
    }));
    api
      .getThread(threadId)
      .then((thread) => {
        if (cancelled) return;
        setState((prev) => ({
          ...prev,
          thread,
          threadState: "ready",
          threadError: null,
          mode: thread.mode,
          threads: mergeThreadListThread(prev.threads, thread),
          durations: { ...prev.durations, ...collectDurations(thread) },
        }));
      })
      .catch((error) => {
        if (cancelled) return;
        setState((prev) => ({
          ...prev,
          threadState: "error",
          threadError: error,
        }));
      });
    return () => {
      cancelled = true;
    };
  }, [api, state.activeThreadId, threadReload]);

  useEffect(() => {
    const activeThreadId = state.activeThreadId;
    if (!activeThreadId) {
      lastEventIdRef.current = null;
      return;
    }
    const threadId: string = activeThreadId;
    let closed = false;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let connection: EventStreamConnection | null = null;
    const initialLast = lastEventIdsByThread.current.get(threadId) ?? null;
    lastEventIdRef.current = initialLast;
    setState((prev) => ({
      ...prev,
      lastEventId: initialLast,
      sseState: "connecting",
    }));

    function connect(): void {
      if (closed) return;
      connection = connectThreadEvents({
        threadId,
        baseUrl,
        lastEventId: lastEventIdRef.current,
        fetchImpl,
        eventSourceFactory,
        handlers: {
          onOpen: () => {
            if (closed) return;
            attempt = 0;
            setState((prev) => ({ ...prev, sseState: "open" }));
          },
          onEvent: (event) => {
            if (closed) return;
            if (event.id) {
              lastEventIdRef.current = event.id;
              lastEventIdsByThread.current.set(threadId, event.id);
            }
            const duration = durationFromEvent(event);
            if (duration !== null && event.event === "message") {
              const record = event.data;
              const messageId =
                record &&
                typeof record === "object" &&
                !Array.isArray(record) &&
                typeof (record as { message_id?: unknown }).message_id ===
                  "string"
                  ? ((record as { message_id: string }).message_id)
                  : "";
              if (messageId) {
                setState((prev) => ({
                  ...prev,
                  durations: { ...prev.durations, [messageId]: duration },
                }));
              }
            }
            setState((prev) => {
              if (!prev.thread || prev.thread.thread_id !== threadId) {
                return event.id ? { ...prev, lastEventId: event.id } : prev;
              }
              const updated = applySseEvent(prev.thread, event);
              return {
                ...prev,
                thread: updated,
                threads:
                  updated === prev.thread
                    ? prev.threads
                    : mergeThreadListThread(prev.threads, updated),
                lastEventId: event.id ? event.id : prev.lastEventId,
              };
            });
          },
          onError: () => {
            if (closed) return;
            setState((prev) => ({ ...prev, sseState: "reconnecting" }));
            scheduleReconnect();
          },
          onClose: () => {
            if (closed) return;
            // The server replays the thread as a finite SSE response and then
            // closes normally; that is completion, not a dropped connection.
            setState((prev) => ({ ...prev, sseState: "synced" }));
          },
        },
      });
    }

    function scheduleReconnect(): void {
      if (closed) return;
      if (attempt >= SSE_RECONNECT_ATTEMPTS) {
        setState((prev) => ({ ...prev, sseState: "closed" }));
        return;
      }
      attempt += 1;
      timer = setTimeout(() => {
        timer = null;
        connect();
      }, SSE_RECONNECT_DELAY_MS);
    }

    connect();
    return () => {
      closed = true;
      if (timer !== null) clearTimeout(timer);
      connection?.close();
    };
  }, [baseUrl, eventSourceFactory, fetchImpl, state.activeThreadId]);

  useEffect(() => {
    if (state.mode !== "work") return;
    let cancelled = false;
    setState((prev) => ({
      ...prev,
      tasksState: "loading",
      tasksError: null,
    }));
    api
      .listWorkTasks()
      .then((tasks) => {
        if (cancelled) return;
        setState((prev) => ({
          ...prev,
          tasks,
          tasksState: "ready",
          tasksError: null,
        }));
      })
      .catch((error) => {
        if (cancelled) return;
        setState((prev) => ({
          ...prev,
          tasksState: "error",
          tasksError: error,
        }));
      });
    return () => {
      cancelled = true;
    };
  }, [api, state.mode, state.tasksRefreshKey]);

  const handleModeChange = (next: AskWorkMode): void => {
    setState((prev) => {
      if (prev.mode === next) return prev;
      if (prev.thread && prev.thread.mode === next && prev.activeThreadId) {
        return { ...prev, mode: next };
      }
      return {
        ...prev,
        mode: next,
        activeThreadId: null,
        thread: null,
        threadState: "idle",
        threadError: null,
        refusal: null,
        sendError: null,
        notice: null,
        uploads: [],
        sseState: "idle",
      };
    });
  };

  const handleSelectThread = (threadId: string): void => {
    setState((prev) => {
      const found = prev.threads.find((item) => item.thread_id === threadId);
      return {
        ...prev,
        activeThreadId: threadId,
        threadState: "idle",
        threadError: null,
        refusal: null,
        sendError: null,
        notice: null,
        actionError: null,
        uploads: [],
        mode: found ? found.mode : prev.mode,
      };
    });
  };

  const handleRetryThread = (): void => {
    setState((prev) => ({
      ...prev,
      threadState: "loading",
      threadError: null,
    }));
    setThreadReload((value) => value + 1);
  };

  const handleCreateThread = async (
    title: string,
    projectId: string,
  ): Promise<void> => {
    setState((prev) => ({
      ...prev,
      creatingThread: true,
      actionError: null,
    }));
    try {
      const created = await api.createThread({
        mode: state.mode,
        title,
        project_id: projectId,
      });
      setState((prev) => ({
        ...prev,
        creatingThread: false,
        actionError: null,
        threads: mergeThreadListThread(prev.threads, created),
        activeThreadId: created.thread_id,
        thread: created,
        threadState: "ready",
        mode: created.mode,
        refusal: null,
        sendError: null,
        notice: null,
      }));
    } catch (error) {
      setState((prev) => ({
        ...prev,
        creatingThread: false,
        actionError: error,
      }));
    }
  };

  const handleSend = async (): Promise<void> => {
    const content = state.composer.trim();
    const loc = state.locale;
    if (!content || state.sending) return;
    if (content.length > 8000) {
      setState((prev) => ({
        ...prev,
        sendError: new AskWorkApiError(
          "INVALID_REQUEST",
          400,
          awT("composerTooLong", loc),
        ),
      }));
      return;
    }
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      setState((prev) => ({
        ...prev,
        sendError: new AskWorkApiError("OFFLINE", 0),
      }));
      return;
    }
    setState((prev) => ({
      ...prev,
      sending: true,
      sendError: null,
      refusal: null,
      notice: null,
      actionError: null,
    }));
    let created: WorkspaceThread | null = null;
    try {
      let target =
        state.thread && state.activeThreadId === state.thread.thread_id
          ? state.thread
          : null;
      if (!target) {
        created = await api.createThread({ mode: state.mode });
        target = created;
        setState((prev) => ({
          ...prev,
          threads: mergeThreadListThread(prev.threads, created as WorkspaceThread),
        }));
      }
      const response = await api.sendMessage(target.thread_id, content, {
        stageWork: state.mode === "work" && state.stageWork,
      });
      const refusal = refusalFromResponse(response, loc);
      setState((prev) => ({
        ...prev,
        sending: false,
        sendError: null,
        composer: "",
        refusal,
        notice: response.staged_work
          ? awT("stagedNotice", prev.locale)
          : prev.notice,
        thread: response.thread,
        threadState: "ready",
        activeThreadId: response.thread.thread_id,
        mode: response.thread.mode,
        threads: mergeThreadListThread(prev.threads, response.thread),
        tasks: response.staged_work
          ? mergeWorkTask(prev.tasks, response.staged_work)
          : prev.tasks,
      }));
    } catch (error) {
      const createdThread = created;
      setState((prev) => {
        if (!createdThread) {
          return { ...prev, sending: false, sendError: error };
        }
        return {
          ...prev,
          sending: false,
          sendError: error,
          thread: createdThread,
          activeThreadId: createdThread.thread_id,
          threadState: "ready",
          mode: createdThread.mode,
          threads: mergeThreadListThread(prev.threads, createdThread),
        };
      });
    }
  };

  const handleFilesPicked = (files: UploadFileLike[]): void => {
    setState((prev) => ({
      ...prev,
      uploads: validateUploads(files, prev.locale),
    }));
  };

  const handleCreateTask = async (
    title: string,
    note: string,
  ): Promise<void> => {
    const loc = state.locale;
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      setState((prev) => ({
        ...prev,
        actionError: new AskWorkApiError(
          "INVALID_REQUEST",
          400,
          awT("workTaskTitleRequired", loc),
        ),
      }));
      return;
    }
    setState((prev) => ({ ...prev, actionError: null }));
    try {
      const created = await api.createWorkTask({
        title: cleanTitle,
        source: "workspace",
        note: note.trim(),
        thread_id: state.activeThreadId ?? undefined,
      });
      setState((prev) => ({
        ...prev,
        tasks: mergeWorkTask(prev.tasks, created),
        tasksState: "ready",
        tasksError: null,
        actionError: null,
        notice: awT("taskCreatedNotice", prev.locale),
      }));
    } catch (error) {
      setState((prev) => ({ ...prev, actionError: error }));
    }
  };

  const handleHandoffTask = async (
    taskId: string,
    toOwnerId: string,
    reason: string,
  ): Promise<void> => {
    const loc = state.locale;
    if (!toOwnerId.trim() || !reason.trim()) {
      setState((prev) => ({
        ...prev,
        actionError: new AskWorkApiError(
          "INVALID_REQUEST",
          400,
          awT("handoffMissing", loc),
        ),
      }));
      return;
    }
    setState((prev) => ({ ...prev, actionError: null }));
    try {
      const updated = await api.handoffWorkTask(taskId, {
        to_owner_id: toOwnerId,
        reason,
      });
      setState((prev) => ({
        ...prev,
        tasks: mergeWorkTask(prev.tasks, updated),
        actionError: null,
        notice: awT("handoffDoneNotice", prev.locale),
      }));
    } catch (error) {
      setState((prev) => ({ ...prev, actionError: error }));
    }
  };

  return (
    <AskWorkView
      state={state}
      actions={{
        onModeChange: handleModeChange,
        onSelectThread: handleSelectThread,
        onRefreshThreads: () =>
          setState((prev) => ({
            ...prev,
            threadsRefreshKey: prev.threadsRefreshKey + 1,
          })),
        onRetryThread: handleRetryThread,
        onCreateThread: (title, projectId) => {
          void handleCreateThread(title, projectId);
        },
        onComposerChange: (value) =>
          setState((prev) => ({ ...prev, composer: value })),
        onStageWorkChange: (checked) =>
          setState((prev) => ({ ...prev, stageWork: checked })),
        onSend: () => {
          void handleSend();
        },
        onDismissRefusal: () =>
          setState((prev) => ({ ...prev, refusal: null })),
        onFollowUp: (text) =>
          setState((prev) => ({ ...prev, composer: text })),
        onFilesPicked: handleFilesPicked,
        onClearUploads: () => setState((prev) => ({ ...prev, uploads: [] })),
        onCreateTask: (title, note) => {
          void handleCreateTask(title, note);
        },
        onHandoffTask: (taskId, toOwnerId, reason) => {
          void handleHandoffTask(taskId, toOwnerId, reason);
        },
        onRetryTasks: () =>
          setState((prev) => ({
            ...prev,
            tasksRefreshKey: prev.tasksRefreshKey + 1,
          })),
      }}
    />
  );
}
