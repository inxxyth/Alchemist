// The plugin shell shared by `/plugin` (embedded) and `/chat` (standalone).
//
// Tabs, copy and geometry come from `lib/plugin.ts` so the vitest suite pins
// them. The Alan tab is wired to the Day 2 chat spine: threads, transcript,
// evidence pills and typed refusals. The panel only reads and proposes — there
// is no send, approve or write control anywhere in this surface.

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import {
  chatReducer,
  initialChatState,
  runStatusText,
  runStatusTone,
  type ChatMessage,
  type ChatThread,
} from "../../lib/chat";
import {
  ALAN_GUARDRAIL,
  DEFAULT_TAB,
  WORKBENCH_LINKS,
  tabsFor,
  type PluginTabId,
  type PluginVariant,
} from "../../lib/plugin";
import { useAsync } from "../../lib/useAsync";
import { EmptyState, ErrorState, Loading } from "../Ui";
import { Composer } from "../chat/Composer";
import { EvidenceRail } from "../chat/EvidenceRail";
import { MessageBubble } from "../chat/MessageBubble";
import { ThreadList } from "../chat/ThreadList";
import { Overview } from "./Overview";

function messageOf(problem: unknown): string {
  return problem instanceof Error ? problem.message : String(problem);
}

function AlanPanel() {
  const [nonce, setNonce] = useState(0);
  const threadsState = useAsync(() => api.chatThreads(), [nonce]);
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [chat, dispatch] = useReducer(chatReducer, initialChatState);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reconnect, setReconnect] = useState(false);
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

  async function send() {
    const content = draft.trim();
    if (!content || !activeId || busy || running) return;
    setBusy(true);
    setError(null);
    try {
      const body = await api.chatSend(activeId, content);
      setDraft("");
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
  const status = chat.error ? "Stream error" : runStatusText(chat.run?.status);
  const tone = runStatusTone(chat.run?.status);
  const lastMessage = chat.messages[chat.messages.length - 1];

  return (
    <div className="alan-chat-panel">
      <div className="alan-chat-grid">
        <section className="card alan-card" aria-label="Conversations">
          {threadsState.loading && threads.length === 0 ? (
            <Loading label="Loading conversations…" />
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

        <section className="card alan-card" aria-label="Evidence">
          <h2>Evidence</h2>
          <EvidenceRail message={lastAnswer} />
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </section>
      </div>

      <section
        className="card alan-card alan-conversation"
        aria-label="Conversation"
      >
        <div
          className="alan-run-status"
          data-testid="alan-status"
          aria-live="polite"
        >
          <span className={`alan-dot alan-dot-${tone}`} aria-hidden="true" />
          <span>{status}</span>
          {chat.run?.run_id ? (
            <span className="muted"> · run {chat.run.run_id.slice(0, 8)}</span>
          ) : null}
        </div>

        <div
          className="alan-transcript"
          role="log"
          aria-live="polite"
          aria-relevant="additions"
          aria-label="Conversation transcript"
          data-testid="alan-transcript"
        >
          {chat.messages.length === 0 ? (
            <EmptyState
              title={activeId ? "No messages yet." : "Start a conversation."}
              detail={
                activeId
                  ? "Ask about the roster, attendance or a policy risk type."
                  : "Create a conversation, then ask about the roster, attendance or a policy risk type."
              }
            />
          ) : (
            chat.messages.map((message) => (
              <MessageBubble key={message.message_id} message={message} />
            ))
          )}
        </div>

        {reconnect ? (
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() =>
              activeId &&
              void openStream(activeId, lastMessage?.created_at ?? null)
            }
          >
            Reconnect
          </button>
        ) : null}

        <Composer
          value={draft}
          onChange={setDraft}
          onSend={() => void send()}
          onCancel={() => void cancel()}
          disabled={!activeId || busy}
          running={running}
          error={error}
        />
      </section>
    </div>
  );
}

function Workbench() {
  return (
    <div className="grid-2 alan-workbench">
      {WORKBENCH_LINKS.map((link) => (
        <Link key={link.to} className="card alan-card alan-workbench-card" to={link.to}>
          <strong>{link.label}</strong>
          <span className="muted">{link.detail}</span>
        </Link>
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
  const tabs = tabsFor(variant);
  const [active, setActive] = useState<PluginTabId>(DEFAULT_TAB);
  const activeTab = tabs.some((tab) => tab.id === active) ? active : DEFAULT_TAB;
  const testId = variant === "chat" ? "alan-chat" : "alan-plugin";

  return (
    <div className={`alan alan-shell alan-shell-${variant}`} data-testid={testId}>
      <header className="alan-header">
        <div>
          <h1>Alchemist · Alan</h1>
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </div>
        <span className="alan-badge" aria-label="Human approval required">
          Human approval required
        </span>
      </header>

      <div className="alan-tabs" role="tablist" aria-label="Alan sections">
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
            {tab.label}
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
