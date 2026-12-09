// Agent-first Alan shell. The home is deliberately spare; the conversation is
// one continuous workspace with a threadline, a goal rail and drawers. It reads
// durable rows and never renders an approval/execute control.

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import {
  chatReducer,
  initialChatState,
  type ChatMessage,
  type ChatRun,
} from "../../lib/chat";
import {
  activeGoal,
  greetingFor,
  goalStatusLabel,
  goalStatusTone,
  latestGoal,
  shortGoal,
  type AgentEffort,
  type AgentGoal,
  type AgentGoalDetail,
  type AgentHome,
  type AgentLatestRun,
  type AgentMode,
  type AgentPlanTask,
} from "../../lib/agentHome";
import {
  goalEventReducer,
  initialGoalEventState,
} from "../../lib/agentEvents";
import { WORKBENCH_LINKS } from "../../lib/plugin";
import { useLocale } from "../LocaleProvider";
import { InlineArtifacts } from "../chat/InlineArtifacts";
import { MessageBubble } from "../chat/MessageBubble";
import { ProposalCard } from "../chat/ProposalCard";
import { useHostBridge } from "../plugin/HostBridge";
import { HostIntegrationCard } from "../plugin/HostIntegrationCard";
import { ActivityThreadline } from "./ActivityThreadline";
import { AgentComposer } from "./AgentComposer";
import { CaughtRail } from "./CaughtRail";
import { GoalRail } from "./GoalRail";
import { OutcomeView } from "./OutcomeView";
import { PulseDrawer } from "./PulseDrawer";
import { WorkPanel } from "./WorkPanel";

type Drawer = "pulse" | "work" | "workbench" | null;

function errorMessage(problem: unknown): string {
  return problem instanceof Error ? problem.message : String(problem);
}

function runningRun(run: ChatRun | null): boolean {
  return run?.status === "PLANNING" || run?.status === "RUNNING";
}

function titleFromGoal(goal: AgentGoal | null): string {
  return goal ? shortGoal(goal.goal_text, 110) : "Alan";
}

export function AgentShell({ variant }: { variant: "plugin" | "chat" }) {
  const { locale, t, toggleLocale } = useLocale();
  const { user } = useAuth();
  const { embedded, close, open } = useHostBridge();
  const [home, setHome] = useState<AgentHome | null>(null);
  const [homeError, setHomeError] = useState<string | null>(null);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [threadTitle, setThreadTitle] = useState<string | null>(null);
  const [goal, setGoal] = useState<AgentGoal | null>(null);
  const [goalState, goalDispatch] = useReducer(
    goalEventReducer,
    initialGoalEventState,
  );
  const [latestRun, setLatestRun] = useState<AgentLatestRun | null>(null);
  const [chat, dispatch] = useReducer(chatReducer, initialChatState);
  const [draft, setDraft] = useState("");
  const [mode, setMode] = useState<AgentMode>("chat");
  const [effort, setEffort] = useState<AgentEffort>("high");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [drawer, setDrawer] = useState<Drawer>(null);
  const streamAbort = useRef<AbortController | null>(null);
  const goalAbort = useRef<AbortController | null>(null);
  const goalSeq = useRef(0);
  const mounted = useRef(true);

  const running = runningRun(chat.run);
  const lastAnswer = useMemo(() => {
    const answers = chat.messages.filter((message) => message.role === "assistant");
    return answers.length > 0 ? answers[answers.length - 1] : null;
  }, [chat.messages]);

  const loadHome = useCallback(async () => {
    try {
      const result = await api.agentHome();
      if (mounted.current) {
        setHome(result);
        setHomeError(null);
      }
    } catch (problem) {
      if (mounted.current) setHomeError(errorMessage(problem));
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void loadHome();
    return () => {
      mounted.current = false;
      streamAbort.current?.abort();
      goalAbort.current?.abort();
    };
  }, [loadHome]);

  const applyGoalDetail = useCallback((detail: AgentGoalDetail) => {
    setGoal(detail.goal);
    setLatestRun(detail.latest_run ?? null);
    goalDispatch({
      type: "snapshot",
      goalId: detail.goal.goal_id,
      status: detail.goal.status,
      waitingReason: detail.goal.waiting_reason ?? null,
      planVersion: detail.goal.plan_version ?? 1,
      events: detail.events,
    });
    const cursor = detail.events.reduce(
      (max, event) => Math.max(max, event.seq),
      0,
    );
    goalSeq.current = cursor;
  }, []);

  const trackGoal = useCallback(
    async (goalId: string) => {
      goalAbort.current?.abort();
      const controller = new AbortController();
      goalAbort.current = controller;
      goalSeq.current = 0;
      goalDispatch({ type: "reset" });
      setLatestRun(null);
      try {
        const detail = await api.agentGoal(goalId);
        if (!mounted.current || controller.signal.aborted) return;
        applyGoalDetail(detail);
        let after = goalSeq.current;
        // The server closes an idle stream after 120s. Reconnect from the last
        // consumed seq while the goal can still produce events.
        for (let round = 0; round < 50; round += 1) {
          let reason: string | undefined;
          await api.streamAgentGoalEvents(
            goalId,
            after,
            controller.signal,
            (frame) => {
              if (frame.type === "event") {
                goalDispatch({ type: "receive", event: frame.event });
                after = Math.max(after, frame.event.seq);
                goalSeq.current = after;
              } else if (frame.type === "error") {
                setError(frame.message);
              } else {
                reason = frame.reason;
              }
            },
          );
          if (controller.signal.aborted) return;
          if (reason !== "TIMEOUT") break;
          await new Promise((resolve) => setTimeout(resolve, 750));
        }
        const refreshed = await api.agentGoal(goalId);
        if (mounted.current && !controller.signal.aborted) {
          applyGoalDetail(refreshed);
        }
      } catch (problem) {
        if (mounted.current && !controller.signal.aborted) {
          setError(errorMessage(problem));
        }
      }
    },
    [applyGoalDetail],
  );

  const openStream = useCallback(
    async (threadId: string, after: string | null) => {
      streamAbort.current?.abort();
      const controller = new AbortController();
      streamAbort.current = controller;
      try {
        await api.streamChat(threadId, after, controller.signal, (event) => {
          dispatch(event);
          if (event.type === "done") void loadHome();
        });
      } catch (problem) {
        if (!controller.signal.aborted) setError(errorMessage(problem));
      }
    },
    [loadHome],
  );

  const openThread = useCallback(
    async (
      threadId: string,
      selectedGoal: AgentGoal | null = null,
      title: string | null = null,
    ) => {
      streamAbort.current?.abort();
      goalAbort.current?.abort();
      goalDispatch({ type: "reset" });
      setLatestRun(null);
      goalSeq.current = 0;
      setError(null);
      setDrawer(null);
      setActiveThreadId(threadId);
      setThreadTitle(title);
      setGoal(selectedGoal);
      dispatch({ type: "reset", messages: [], run: null });
      try {
        const body = await api.chatThread(threadId);
        if (!mounted.current) return;
        dispatch({ type: "reset", messages: body.messages, run: body.run });
        if (selectedGoal) void trackGoal(selectedGoal.goal_id);
        if (body.run && runningRun(body.run)) {
          const last = body.messages[body.messages.length - 1] as
            | ChatMessage
            | undefined;
          void openStream(threadId, last?.created_at ?? null);
        }
      } catch (problem) {
        if (mounted.current) setError(errorMessage(problem));
      }
    },
    [openStream, trackGoal],
  );

  const openGoal = useCallback(
    (selected: AgentGoal) => {
      if (selected.thread_id) void openThread(selected.thread_id, selected);
    },
    [openThread],
  );

  function newGoal() {
    streamAbort.current?.abort();
    goalAbort.current?.abort();
    setActiveThreadId(null);
    setThreadTitle(null);
    setGoal(null);
    goalDispatch({ type: "reset" });
    setLatestRun(null);
    goalSeq.current = 0;
    setDraft("");
    setError(null);
    setDrawer(null);
    dispatch({ type: "reset", messages: [], run: null });
  }

  async function sendContent(raw: string, force = false) {
    const content = raw.trim();
    if (!content || (busy && !force)) return;
    if (running && !force) return;
    setBusy(true);
    setError(null);
    try {
      let threadId = activeThreadId;
      if (!threadId) {
        const created = await api.chatCreateThread(content.slice(0, 80));
        threadId = created.thread.thread_id;
        if (!mounted.current) return;
        setActiveThreadId(threadId);
        dispatch({ type: "reset", messages: [], run: null });
      }
      const continuing = goal && !["SUCCEEDED", "CANCELLED", "FAILED"].includes(goal.status);
      if (goal?.status === "WAITING_INPUT" && goal.goal_id) {
        const answered = await api.agentAnswer(goal.goal_id, content);
        if (!mounted.current) return;
        setDraft("");
        setGoal(answered.goal);
        void loadHome();
        void trackGoal(goal.goal_id);
        return;
      }
      const body = await api.chatSend(threadId, content, {
        mode,
        effort,
        goalId: continuing ? goal?.goal_id : null,
      });
      if (!mounted.current) return;
      setDraft("");
      dispatch({ type: "message", message: body.message });
      dispatch({ type: "run", run: body.run });
      if (body.goal) setGoal(body.goal);
      void loadHome();
      if (body.goal) void trackGoal(body.goal.goal_id);
      void openStream(threadId, body.message.created_at ?? null);
    } catch (problem) {
      if (mounted.current) setError(errorMessage(problem));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function stopRun() {
    if (!activeThreadId) return;
    try {
      await api.chatCancel(activeThreadId);
      await loadHome();
    } catch (problem) {
      setError(errorMessage(problem));
    }
  }

  async function redirectRun() {
    if (!activeThreadId || !draft.trim()) return;
    setBusy(true);
    try {
      await api.chatCancel(activeThreadId);
      const deadline = Date.now() + 6000;
      while (Date.now() < deadline) {
        const current = await api.chatThread(activeThreadId);
        if (!runningRun(current.run)) {
          dispatch({ type: "reset", messages: current.messages, run: current.run });
          break;
        }
        await new Promise((resolve) => setTimeout(resolve, 150));
      }
      await sendContent(draft);
    } catch (problem) {
      setError(errorMessage(problem));
    } finally {
      setBusy(false);
    }
  }

  const selectedActiveGoal = activeGoal(home);
  const latest = latestGoal(home);
  const rawName = (user?.user?.name ?? "").trim();
  const role = (user?.user?.role ?? "").trim().toLowerCase();
  const name = rawName && role !== "service"
    ? rawName.split(/\s+/)[0]
    : "Principal";
  const greeting = `${greetingFor(new Date(), locale)}, ${name}`;
  const liveGoal = useMemo(() => {
    if (!goal) return goal;
    const planEvents = goalState.events.filter((event) => {
      if (!["plan.created", "plan.revised", "plan.updated"].includes(event.type)) {
        return false;
      }
      return Boolean(event.payload && Array.isArray(event.payload.plan));
    });
    const latest = planEvents[planEvents.length - 1];
    if (!latest?.payload) {
      return {
        ...goal,
        plan_version: Math.max(goal.plan_version ?? 1, goalState.planVersion),
      };
    }
    return {
      ...goal,
      current_plan: latest.payload.plan as AgentPlanTask[],
      plan_version: typeof latest.plan_version === "number"
        ? latest.plan_version
        : Math.max(goal.plan_version ?? 1, goalState.planVersion),
    };
  }, [goal, goalState.events, goalState.planVersion]);
  const homeGoals = home
    ? [selectedActiveGoal, latest].filter(
        (item, index, list): item is AgentGoal =>
          Boolean(item) &&
          list.findIndex((candidate) => candidate?.goal_id === item?.goal_id) === index,
      )
    : [];

  return (
    <div
      className={`alan-agent-shell alan-agent-${variant}${activeThreadId ? " has-thread" : ""}`}
      data-testid={variant === "plugin" ? "alan-plugin" : "alan-chat"}
    >
      <header className="alan-agent-chrome">
        <button
          type="button"
          className="alan-agent-wordmark"
          onClick={newGoal}
          aria-label="Alan home"
        >
          <span className="alan-agent-mark" aria-hidden="true">⚗</span>
          <span className="alan-agent-wordmark-copy">
            <span>Alan</span>
            <small>by Alchemist</small>
          </span>
        </button>
        <div className="alan-agent-chrome-actions">
          <button
            type="button"
            className="alan-agent-pulse-button"
            onClick={() => setDrawer("pulse")}
            aria-label={t("agentPulse")}
          >
            <span
              className={`alan-agent-status-dot${
                (home?.pulse_count ?? 0) > 0 ? " has-pulse" : ""
              }`}
            />
            {t("agentPulse")}
            {home?.pulse_count ? (
              <span className="alan-agent-count">{home.pulse_count}</span>
            ) : null}
          </button>
          <button
            type="button"
            className="alan-agent-chrome-button"
            onClick={() => setDrawer("workbench")}
          >
            {t("agentWorkbench")}
          </button>
          <button
            type="button"
            className="alan-agent-chrome-button"
            onClick={toggleLocale}
            aria-label="Switch language"
          >
            {locale === "en" ? "ع" : "EN"}
          </button>
          {embedded ? (
            <button
              type="button"
              className="alan-agent-chrome-button"
              data-testid="alan-host-close"
              aria-label={t("hostClose")}
              onClick={close}
            >
              ×
            </button>
          ) : null}
        </div>
      </header>

      {!activeThreadId ? (
        <div className="alan-agent-home-layout">
          <main className="alan-agent-home" aria-label={t("agentHomeAria")}>
            <p className="alan-agent-home-eyebrow">Alan · School operations</p>
          <div className="alan-agent-greeting">
            <span className="alan-agent-mark alan-agent-mark-large" aria-hidden="true">⚗</span>
            <h1>{greeting}</h1>
          </div>
          <p className="alan-agent-context">
            {t("agentGst")} ·{" "}
            {home?.agent?.model_available === false
              ? t("agentUnavailable")
              : t("agentReady")}
            {home?.needs_you ? ` · ${home.needs_you} ${t("needsYou")}` : ""}
          </p>
          <AgentComposer
            value={draft}
            onChange={setDraft}
            onSend={() => void sendContent(draft)}
            mode={mode}
            onMode={setMode}
            effort={effort}
            onEffort={setEffort}
            disabled={busy}
            error={error}
          />
          <p className="alan-agent-intro">{t("agentAskIntro")}</p>
          {user &&
          (user.user.role === "guest" || user.role_source === "default") ? (
            <div className="alan-agent-host-fallback">
              <HostIntegrationCard />
            </div>
          ) : null}
          {homeError ? <p className="alan-agent-error">{homeError}</p> : null}
          {homeGoals.length > 0 ? (
            <ul className="alan-agent-home-goals" aria-label={t("agentRecent")}>
              {homeGoals.map((item) => (
                <li key={item.goal_id}>
                  <button type="button" onClick={() => openGoal(item)}>
                    <span
                      className={`alan-goal-dot alan-goal-dot-${goalStatusTone(item.status)}`}
                    />
                    <span>{shortGoal(item.goal_text, 86)}</span>
                    <small>{goalStatusLabel(item.status)}</small>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          <p className="alan-agent-handoff">{t("agentHandoff")}</p>
          </main>
          <CaughtRail
            onOpenThread={(threadId, title) =>
              void openThread(threadId, null, title)
            }
            onOpenPulse={() => setDrawer("pulse")}
            onChanged={() => void loadHome()}
          />
        </div>
      ) : (
        <div className="alan-agent-workspace">
          <GoalRail
            home={home}
            activeGoalId={goal?.goal_id ?? null}
            onOpen={openGoal}
            onNew={newGoal}
          />
          <main className="alan-agent-conversation">
            <header className="alan-agent-thread-head">
              <div>
                <p className="alan-agent-eyebrow">
                  {liveGoal
                    ? goalStatusLabel(liveGoal.status)
                    : threadTitle
                      ? t("caughtLive")
                      : t("agentActivity")}
                </p>
                <h1>{threadTitle ?? (goal ? titleFromGoal(goal) : "Alan")}</h1>
                {goal?.waiting_reason ? (
                  <p className="alan-agent-waiting" role="status">
                    {goal.waiting_reason}
                  </p>
                ) : null}
              </div>
              <div className="alan-agent-thread-actions">
                <button
                  type="button"
                  className="alan-agent-chrome-button"
                  onClick={() => setDrawer("work")}
                >
                  {t("agentActivity")}
                </button>
                <button
                  type="button"
                  className="alan-agent-chrome-button"
                  onClick={newGoal}
                >
                  + {t("agentNew")}
                </button>
              </div>
            </header>

            <section
              className="alan-agent-transcript"
              role="log"
              aria-live="polite"
              aria-label={t("conversationTranscript")}
            >
              {chat.messages.length === 0 ? (
                <div className="alan-agent-empty">
                  <span className="alan-agent-mark" aria-hidden="true">⚗</span>
                  <p>{t("agentAskIntro")}</p>
                </div>
              ) : (
                chat.messages.map((message) => (
                  <MessageBubble key={message.message_id} message={message} />
                ))
              )}
            </section>

            <OutcomeView
              outcome={latestRun?.outcome ?? null}
              status={liveGoal?.status ?? latestRun?.status ?? null}
            />
            {latestRun?.refusal_reason ? (
              <p className="alan-agent-note" role="status">
                Alan stopped: {latestRun.refusal_reason}
              </p>
            ) : null}

            <ActivityThreadline run={chat.run} goal={liveGoal} expert={false} />
            <InlineArtifacts runId={lastAnswer?.run_id ?? chat.run?.run_id ?? null} />
            <ProposalCard run={chat.run} answer={lastAnswer} />

            <div className="alan-agent-docked-composer">
              <AgentComposer
                value={draft}
                onChange={setDraft}
                onSend={() => void sendContent(draft)}
                onStop={() => void stopRun()}
                onRedirect={() => void redirectRun()}
                mode={mode}
                onMode={setMode}
                effort={effort}
                onEffort={setEffort}
                disabled={busy}
                running={running}
                error={error}
                voiceThreadId={activeThreadId}
                runStatus={chat.run?.status ?? null}
                lastAnswer={lastAnswer}
                onVoiceTranscript={async (text) => {
                  await sendContent(text);
                }}
                onVoiceStop={() => void stopRun()}
                compact
              />
            </div>
          </main>
        </div>
      )}

      <PulseDrawer open={drawer === "pulse"} onClose={() => setDrawer(null)} />
      <WorkPanel
        open={drawer === "work"}
        onClose={() => setDrawer(null)}
        run={chat.run}
        goal={liveGoal}
        events={goalState.events}
        outcome={latestRun?.outcome ?? null}
        lastAnswer={lastAnswer}
      />
      {drawer === "workbench" ? (
        <div className="alan-drawer-backdrop" role="presentation" onClick={() => setDrawer(null)}>
          <aside
            className="alan-drawer alan-workbench-drawer"
            role="dialog"
            aria-modal="true"
            aria-label={t("agentWorkbench")}
            onClick={(event) => event.stopPropagation()}
          >
            <header className="alan-drawer-head">
              <h2>{t("agentWorkbench")}</h2>
              <button type="button" className="alan-agent-icon-button" aria-label="Close" onClick={() => setDrawer(null)}>
                ×
              </button>
            </header>
            <p className="muted">
              Existing school pages remain available. Alan is the agent surface;
              these are the underlying desks.
            </p>
            <ul className="alan-workbench-links">
              {WORKBENCH_LINKS.map((link) => (
                <li key={link.to}>
                  {embedded ? (
                    <button type="button" onClick={() => open(link.to)}>
                      <strong>{link.label}</strong>
                      <span>{link.detail}</span>
                    </button>
                  ) : (
                    <Link to={link.to}>
                      <strong>{link.label}</strong>
                      <span>{link.detail}</span>
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </aside>
        </div>
      ) : null}
    </div>
  );
}
