// The plugin shell shared by `/plugin` (embedded) and `/chat` (standalone).
//
// Tabs, copy and geometry come from `lib/plugin.ts` so the vitest suite pins
// them; the displayed labels come from `lib/branding.ts` so English and Arabic
// stay in one place. The Alan tab is wired to the Day 2 chat spine: threads,
// transcript, evidence pills and typed refusals. The panel only reads and
// proposes — there is no send, approve or write control anywhere in this
// surface.

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import {
  chatReducer,
  initialChatState,
  runProgress,
  runStatusTone,
  type ChatMessage,
  type ChatThread,
} from "../../lib/chat";
import {
  DEFAULT_TAB,
  tabsFor,
  type PluginTabId,
  type PluginVariant,
} from "../../lib/plugin";
import type { MessageKey } from "../../lib/branding";
import { useAsync } from "../../lib/useAsync";
import { EmptyState, ErrorState, Loading, Section } from "../Ui";
import { Composer } from "../chat/Composer";
import { EvidenceRail } from "../chat/EvidenceRail";
import { FollowUps } from "../chat/FollowUps";
import { InlineArtifacts } from "../chat/InlineArtifacts";
import { MessageBubble } from "../chat/MessageBubble";
import { PlanCard } from "../chat/PlanCard";
import { ProposalCard } from "../chat/ProposalCard";
import { SubagentActivity } from "../chat/SubagentActivity";
import { ThreadList } from "../chat/ThreadList";
import { useLocale } from "../LocaleProvider";
import { Overview } from "./Overview";
import { useHostBridge } from "./HostBridge";

const TAB_KEYS: Record<PluginTabId, MessageKey> = {
  overview: "tabOverview",
  alan: "tabAlan",
  workbench: "tabWorkbench",
};

const WORKBENCH_LABEL_KEYS: Record<string, MessageKey> = {
  "/": "dashboard",
  "/artifacts": "artifacts",
  "/agent": "agent",
  "/attendance": "attendance",
  "/clinic": "clinic",
  "/compliance": "compliance",
  "/grading": "grading",
  "/curriculum": "curriculum",
  "/substitutes": "substitutes",
  "/executive": "executive",
  "/sinker": "sinker",
  "/approvals": "approvals",
  "/audit": "audit",
  "/graph": "graph",
  "/templates": "templates",
  "/connectors": "connectors",
};

const WORKBENCH_DETAIL_KEYS: Record<string, MessageKey> = {
  "/": "workbenchDashboard",
  "/artifacts": "workbenchArtifacts",
  "/agent": "workbenchAgent",
  "/attendance": "workbenchAttendance",
  "/clinic": "workbenchClinic",
  "/compliance": "workbenchCompliance",
  "/grading": "workbenchGrading",
  "/curriculum": "workbenchCurriculum",
  "/substitutes": "workbenchSubstitutes",
  "/executive": "workbenchExecutive",
  "/sinker": "workbenchSinker",
  "/approvals": "workbenchApprovals",
  "/audit": "workbenchAudit",
  "/graph": "workbenchGraph",
  "/templates": "workbenchTemplates",
  "/connectors": "connectorsSubtitle",
};

const WORKBENCH_GROUPS: { labelKey: MessageKey; paths: string[] }[] = [
  {
    labelKey: "navWork",
    paths: [
      "/", "/agent", "/attendance", "/clinic", "/compliance", "/grading",
      "/curriculum", "/substitutes", "/executive", "/sinker", "/artifacts",
    ],
  },
  {
    labelKey: "navTrust",
    paths: ["/approvals", "/audit", "/graph"],
  },
  {
    labelKey: "navSettings",
    paths: ["/templates", "/connectors"],
  },
];

function statusKey(status: string | null | undefined): MessageKey {
  switch (status) {
    case "PLANNING":
    case "RUNNING":
      return "statusRunning";
    case "SUCCEEDED":
      return "statusAnswered";
    case "REFUSED":
      return "statusRefused";
    case "NEEDS_INPUT":
      return "statusNeedsInput";
    case "CANCELLED":
      return "statusStopped";
    case "FAILED":
    case "BUDGET_EXCEEDED":
      return "statusStoppedBeforeAnswer";
    default:
      return "statusReady";
  }
}

function messageOf(problem: unknown): string {
  return problem instanceof Error ? problem.message : String(problem);
}

function AlanPanel() {
  const { t } = useLocale();
  const [nonce, setNonce] = useState(0);
  const threadsState = useAsync(() => api.chatThreads(), [nonce]);
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [chat, dispatch] = useReducer(chatReducer, initialChatState);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reconnect, setReconnect] = useState(false);
  const [expert, setExpert] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (threadsState.data) setThreads(threadsState.data.threads);
  }, [threadsState.data]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const openStream = useCallback(
    async (threadId: string, after: string | null) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setReconnect(false);
      try {
        await api.streamChat(threadId, after, controller.signal, (event) => {
          dispatch(event);
          if (event.type === "message") {
            setThreads((previous) =>
              previous.map((thread) =>
                thread.thread_id === threadId
                  ? {
                      ...thread,
                      last_message_at:
                        event.message.created_at ?? thread.last_message_at,
                    }
                  : thread,
              ),
            );
          }
        });
      } catch (problem) {
        if (controller.signal.aborted) return;
        setReconnect(true);
        setError(messageOf(problem));
      }
    },
    [],
  );

  const selectThread = useCallback(
    async (threadId: string) => {
      abortRef.current?.abort();
      setActiveId(threadId);
      setError(null);
      setReconnect(false);
      dispatch({ type: "reset", messages: [], run: null });
      try {
        const body = await api.chatThread(threadId);
        dispatch({ type: "reset", messages: body.messages, run: body.run });
        setThreads((previous) =>
          previous.map((thread) =>
            thread.thread_id === threadId ? body.thread : thread,
          ),
        );
        if (
          body.run &&
          (body.run.status === "PLANNING" || body.run.status === "RUNNING")
        ) {
          const last = body.messages[body.messages.length - 1] as
            | ChatMessage
            | undefined;
          void openStream(threadId, last?.created_at ?? null);
        }
      } catch (problem) {
        setError(messageOf(problem));
      }
    },
    [openStream],
  );

  useEffect(() => {
    if (activeId === null && threads.length > 0) {
      void selectThread(threads[0].thread_id);
    }
  }, [activeId, threads, selectThread]);

  async function createThread() {
    abortRef.current?.abort();
    setBusy(true);
    setError(null);
    try {
      const body = await api.chatCreateThread();
      setThreads((previous) => [
        body.thread,
        ...previous.filter((thread) => thread.thread_id !== body.thread.thread_id),
      ]);
      setActiveId(body.thread.thread_id);
      dispatch({ type: "reset", messages: [], run: null });
      setDraft("");
    } catch (problem) {
      setError(messageOf(problem));
    } finally {
      setBusy(false);
    }
  }

  const running =
    chat.run?.status === "PLANNING" || chat.run?.status === "RUNNING";

  async function waitForRunEnd(threadId: string) {
    for (let attempt = 0; attempt < 40; attempt += 1) {
      const current = await api.chatThread(threadId);
      const status = current.run?.status;
      if (!current.run || (status !== "PLANNING" && status !== "RUNNING")) {
        return current;
      }
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    return null;
  }

  async function sendContent(
    raw: string,
    clearDraft = false,
    redirect = false,
  ) {
    const content = raw.trim();
    if (!content || !activeId || busy) return;
    if (running && !redirect) return;
    setBusy(true);
    setError(null);
    try {
      if (running && redirect) {
        // Interrupt first: the server's one-active-run guarantee stays intact,
        // and the new instruction runs through the ordinary evidence path.
        await api.chatCancel(activeId);
        const stopped = await waitForRunEnd(activeId);
        if (stopped) {
          dispatch({ type: "reset", messages: stopped.messages, run: stopped.run });
        }
      }
      const body = await api.chatSend(activeId, content);
      if (clearDraft) setDraft("");
      dispatch({ type: "message", message: body.message });
      dispatch({ type: "run", run: body.run });
      setThreads((previous) =>
        previous.map((thread) =>
          thread.thread_id === activeId ? body.thread : thread,
        ),
      );
      void openStream(activeId, body.message.created_at ?? null);
    } catch (problem) {
      setError(messageOf(problem));
    } finally {
      setBusy(false);
    }
  }

  async function send() {
    await sendContent(draft, true);
  }

  async function redirect() {
    await sendContent(draft, true, true);
  }

  async function cancel() {
    if (!activeId) return;
    try {
      await api.chatCancel(activeId);
    } catch (problem) {
      setError(messageOf(problem));
    }
  }

  const answers = chat.messages.filter((message) => message.role === "assistant");
  const lastAnswer = answers.length > 0 ? answers[answers.length - 1] : null;
  const status = chat.error ? t("statusStreamError") : t(statusKey(chat.run?.status));
  const tone = runStatusTone(chat.run?.status);
  const progress = runProgress(chat.run);
  const completedSteps = progress && progress.total > 0
    ? Math.max(0, Math.min(progress.current - 1, progress.total))
    : 0;
  const lastMessage = chat.messages[chat.messages.length - 1];

  return (
    <div className="alan-chat-panel">
      <div className="alan-chat-grid">
        <section className="card alan-card" aria-label={t("conversationsHeading")}>
          {threadsState.loading && threads.length === 0 ? (
            <Loading label={t("loadingConversations")} />
          ) : threadsState.error && threads.length === 0 ? (
            <ErrorState
              error={threadsState.error}
              onRetry={() => setNonce((value) => value + 1)}
            />
          ) : (
            <ThreadList
              threads={threads}
              activeId={activeId}
              onSelect={(threadId) => void selectThread(threadId)}
              onNew={() => void createThread()}
              busy={busy}
            />
          )}
        </section>

        <section
          className="card alan-card alan-conversation"
          aria-label={t("conversationSection")}
        >
          <div
            className="alan-run-status"
            data-testid="alan-status"
            aria-live="polite"
          >
            <span className={`alan-dot alan-dot-${tone}`} aria-hidden="true" />
            <span>{status}</span>
            <span
              className="alan-view-toggle"
              role="group"
              aria-label={t("viewModeAria")}
            >
              <button
                type="button"
                aria-pressed={!expert}
                className={!expert ? "active" : ""}
                onClick={() => setExpert(false)}
              >
                {t("viewSimple")}
              </button>
              <button
                type="button"
                aria-pressed={expert}
                className={expert ? "active" : ""}
                onClick={() => setExpert(true)}
              >
                {t("viewExpert")}
              </button>
            </span>
          </div>

          {progress ? (
            <div
              className="alan-run-progress"
              data-testid="alan-progress"
              aria-live="polite"
            >
              <span className="alan-run-progress-label">
                {progress.current > 0 && progress.total > 0 && progress.tool
                  ? t("progressStep", {
                      current: progress.current,
                      total: progress.total,
                      tool: progress.tool,
                    })
                  : t("progressPlanning")}
              </span>
              {progress.total > 0 ? (
                <span
                  className="alan-run-progress-track"
                  role="progressbar"
                  aria-valuemin={0}
                  aria-valuemax={progress.total}
                  aria-valuenow={completedSteps}
                  aria-label={t("statusRunning")}
                >
                  <span
                    className="alan-run-progress-fill"
                    style={{
                      transform: `scaleX(${completedSteps / progress.total})`,
                    }}
                  />
                </span>
              ) : null}
            </div>
          ) : null}

          <div
            className="alan-transcript"
            role="log"
            aria-live="polite"
            aria-relevant="additions"
            aria-label={t("conversationTranscript")}
            data-testid="alan-transcript"
          >
            {chat.messages.length === 0 ? (
              <EmptyState
                title={activeId ? t("noMessagesYet") : t("startConversation")}
                detail={
                  activeId
                    ? t("askIntro")
                    : t("createThreadIntro")
                }
              />
            ) : (
              chat.messages.map((message) => (
                <MessageBubble key={message.message_id} message={message} />
              ))
            )}
          </div>

          <PlanCard run={chat.run} expert={expert} />
          <SubagentActivity run={chat.run} />
          <ProposalCard run={chat.run} answer={lastAnswer} />
          <InlineArtifacts
            runId={lastAnswer?.run_id ?? chat.run?.run_id ?? null}
          />
          <FollowUps
            run={chat.run}
            disabled={running || busy}
            onSelect={(prompt) => void sendContent(prompt)}
          />

          {reconnect ? (
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() =>
                activeId &&
                void openStream(activeId, lastMessage?.created_at ?? null)
              }
            >
              {t("reconnect")}
            </button>
          ) : null}

          <Composer
            value={draft}
            onChange={setDraft}
            onSend={() => void send()}
            onCancel={() => void cancel()}
            onRedirect={() => void redirect()}
            disabled={!activeId || busy}
            running={running}
            error={error}
            voiceThreadId={activeId}
            runStatus={chat.run?.status ?? null}
            lastAnswer={lastAnswer}
            onVoiceTranscript={(text) => sendContent(text)}
            onVoiceStop={() => void cancel()}
          />
        </section>

        <section className="card alan-card" aria-label={t("evidenceSection")}>
          <h2>{t("evidenceHeading")}</h2>
          <EvidenceRail message={lastAnswer} />
          <p className="muted">{t("alanGuardrail")}</p>
        </section>
      </div>
    </div>
  );
}

function Workbench() {
  const { t } = useLocale();
  const { embedded, open } = useHostBridge();
  return (
    <div className="alan-workbench-groups">
      {WORKBENCH_GROUPS.map((group) => (
        <Section
          key={group.labelKey}
          title={t(group.labelKey)}
          count={group.paths.length}
          defaultOpen
        >
          <div className="grid-2 alan-workbench">
            {group.paths.map((to) => {
              const labelKey = WORKBENCH_LABEL_KEYS[to];
              if (!labelKey) return null;
              const detail = t(WORKBENCH_DETAIL_KEYS[to]);
              // Embedded: the host owns navigation (PLAN §2.1), so the card
              // asks the host to open the page instead of routing inside the
              // frame.
              return embedded ? (
                <button
                  key={to}
                  type="button"
                  className="card alan-card alan-workbench-card"
                  onClick={() => open(to)}
                >
                  <strong>{t(labelKey)}</strong>
                  <span className="muted">{detail}</span>
                </button>
              ) : (
                <Link key={to} className="card alan-card alan-workbench-card" to={to}>
                  <strong>{t(labelKey)}</strong>
                  <span className="muted">{detail}</span>
                </Link>
              );
            })}
          </div>
        </Section>
      ))}
    </div>
  );
}

function panelFor(tab: PluginTabId) {
  switch (tab) {
    case "overview":
      return <Overview />;
    case "alan":
      return <AlanPanel />;
    case "workbench":
      return <Workbench />;
  }
}

export function PluginShell({ variant }: { variant: PluginVariant }) {
  const { t } = useLocale();
  const { embedded, close } = useHostBridge();
  const tabs = tabsFor(variant);
  const [active, setActive] = useState<PluginTabId>(DEFAULT_TAB);
  const activeTab = tabs.some((tab) => tab.id === active) ? active : DEFAULT_TAB;
  const testId = variant === "chat" ? "alan-chat" : "alan-plugin";

  return (
    <div className={`alan alan-shell alan-shell-${variant}`} data-testid={testId}>
      <header className="alan-header">
        <div>
          <h1>{t("pluginTitle")}</h1>
        </div>
        <div className="alan-header-actions">
          {embedded ? (
            <button
              type="button"
              className="btn btn-ghost"
              data-testid="alan-host-close"
              onClick={close}
            >
              {t("hostClose")}
            </button>
          ) : null}
        </div>
      </header>

      <div className="alan-tabs" role="tablist" aria-label={t("alanSections")}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`alan-tab-${variant}-${tab.id}`}
            aria-selected={activeTab === tab.id}
            aria-controls={`alan-panel-${variant}-${tab.id}`}
            className={activeTab === tab.id ? "alan-tab active" : "alan-tab"}
            onClick={() => setActive(tab.id)}
          >
            {t(TAB_KEYS[tab.id])}
          </button>
        ))}
      </div>

      <div className="alan-panels">
        {tabs.map((tab) => (
          <section
            key={tab.id}
            role="tabpanel"
            id={`alan-panel-${variant}-${tab.id}`}
            aria-labelledby={`alan-tab-${variant}-${tab.id}`}
            hidden={activeTab !== tab.id}
            className="alan-tabpanel"
          >
            {panelFor(tab.id)}
          </section>
        ))}
      </div>
    </div>
  );
}
