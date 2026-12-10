// The proactive rail on the Alan home.
//
// Three states share one column on the right:
//   1. a notification list of things Alan caught;
//   2. the plain-English conversation for one caught item;
//   3. a quiet "on the lookout" card when there is nothing to report.
//
// Cards are notifications, not actions. Opening one asks the server for the
// durable caught thread; every later turn is an ordinary read/propose chat
// turn, so nothing here can send or write without an approval.

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";
import { api } from "../../api/client";
import type { AgentPulseEvent } from "../../lib/agentHome";
import {
  caughtContext,
  caughtFreshness,
  caughtStatus,
  caughtSuggestions,
  detailOf,
  domainOf,
  groupCaughtEvents,
  headlineOf,
  isVisible,
  markEventsSeen,
  readSeenEvents,
  relativeTime,
  unseenEvents,
  type CaughtDomain,
  type CaughtThreadResponse,
} from "../../lib/caught";
import {
  chatReducer,
  initialChatState,
  refusalOf,
  type ChatMessage,
} from "../../lib/chat";
import { useLocale } from "../LocaleProvider";
import { RefusalNotice } from "../chat/RefusalNotice";

const POLL_MS = 25_000;
const MAX_CARDS = 6;
const TOAST_MS = 9_000;

function errorMessage(problem: unknown): string {
  return problem instanceof Error ? problem.message : String(problem);
}

function runningRun(status: string | null | undefined): boolean {
  return status === "PLANNING" || status === "RUNNING";
}

export interface CaughtRailProps {
  onOpenThread: (threadId: string, title: string) => void;
  onOpenPulse: () => void;
  onChanged: () => void;
}

export function CaughtRail({
  onOpenThread,
  onOpenPulse,
  onChanged,
}: CaughtRailProps) {
  const { t } = useLocale();
  const [pulse, setPulse] = useState<AgentPulseEvent[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [seen, setSeen] = useState<Set<number>>(new Set());
  const [toast, setToast] = useState<{
    event: AgentPulseEvent;
    count: number;
  } | null>(null);
  const [caught, setCaught] = useState<CaughtThreadResponse | null>(null);
  const [openingId, setOpeningId] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [chat, dispatch] = useReducer(chatReducer, initialChatState);
  const seenRef = useRef<Set<number>>(new Set());
  const eventsRef = useRef<AgentPulseEvent[]>([]);
  const caughtRef = useRef<CaughtThreadResponse | null>(null);
  const onChangedRef = useRef(onChanged);
  const mounted = useRef(true);
  const streamAbort = useRef<AbortController | null>(null);
  const chatTitleRef = useRef<HTMLHeadingElement | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  const events = useMemo(
    () => (pulse ?? []).filter(isVisible),
    [pulse],
  );
  const unseenIds = useMemo(
    () => new Set(unseenEvents(events, seen).map((event) => event.event_id)),
    [events, seen],
  );
  const running = runningRun(chat.run?.status);

  useEffect(() => {
    caughtRef.current = caught;
  }, [caught]);

  useEffect(() => {
    eventsRef.current = events;
  }, [events]);

  useEffect(() => {
    onChangedRef.current = onChanged;
  }, [onChanged]);

  const markSeenIds = useCallback((ids: number[]) => {
    if (ids.length === 0) return;
    markEventsSeen(ids);
    const next = new Set(seenRef.current);
    for (const id of ids) next.add(id);
    seenRef.current = next;
    setSeen(next);
  }, []);

  const dismissToast = useCallback(() => {
    const fresh = unseenEvents(eventsRef.current, seenRef.current);
    markSeenIds(fresh.map((event) => event.event_id));
    setToast(null);
  }, [markSeenIds]);

  const load = useCallback(async (announce: boolean, spinner = false) => {
    if (spinner) setChecking(true);
    try {
      const result = await api.agentPulse(50);
      if (!mounted.current) return;
      const visible = (result.events ?? []).filter(isVisible);
      setPulse(visible);
      setError(null);
      if (announce) {
        const fresh = unseenEvents(visible, seenRef.current);
        if (fresh.length > 0) {
          setToast((current) =>
            current ?? { event: fresh[0], count: fresh.length },
          );
          const known = new Set(
            eventsRef.current.map((event) => event.event_id),
          );
          if (fresh.some((event) => !known.has(event.event_id))) {
            // Keep the header's Pulse badge in step with the rail without
            // polling the whole home payload on every tick.
            onChangedRef.current();
          }
        }
      }
    } catch (problem) {
      if (mounted.current) setError(errorMessage(problem));
    } finally {
      if (spinner && mounted.current) setChecking(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    const initial = readSeenEvents();
    seenRef.current = initial;
    setSeen(initial);
    void load(true).finally(() => {
      if (mounted.current) setLoading(false);
    });
    return () => {
      mounted.current = false;
      streamAbort.current?.abort();
    };
  }, [load]);

  // A new school event should arrive without a page refresh. Poll only while
  // the rail is on screen, the tab is visible and no caught conversation is
  // open; a sleeping tab must not spend the demo's credit.
  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible" && !caughtRef.current) {
        void load(true);
      }
    };
    const timer = window.setInterval(refresh, POLL_MS);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [load]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(dismissToast, TOAST_MS);
    return () => window.clearTimeout(timer);
  }, [toast, dismissToast]);

  useEffect(() => {
    if (caught) chatTitleRef.current?.focus();
  }, [caught]);

  useEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [chat.messages.length, running]);

  const openCaught = useCallback(
    async (event: AgentPulseEvent) => {
      setChatError(null);
      setOpeningId(event.event_id);
      markSeenIds([event.event_id]);
      setToast(null);
      try {
        const result = await api.agentCaughtThread(event.event_id);
        if (!mounted.current) return;
        setCaught(result);
        dispatch({ type: "reset", messages: result.messages, run: null });
      } catch (problem) {
        if (mounted.current) setChatError(errorMessage(problem));
      } finally {
        if (mounted.current) setOpeningId(null);
      }
    },
    [markSeenIds],
  );

  const stream = useCallback(
    async (threadId: string, after: string | null) => {
      streamAbort.current?.abort();
      const controller = new AbortController();
      streamAbort.current = controller;
      try {
        await api.streamChat(threadId, after, controller.signal, (event) => {
          if (!mounted.current) return;
          dispatch(event);
          if (event.type === "done") {
            onChanged();
            void load(false);
          }
        });
      } catch (problem) {
        if (!controller.signal.aborted && mounted.current) {
          setChatError(errorMessage(problem));
        }
      }
    },
    [load, onChanged],
  );

  async function sendCaught() {
    const text = draft.trim();
    if (!text || !caught || busy || running) return;
    setBusy(true);
    setChatError(null);
    try {
      const body = await api.chatSend(caught.thread.thread_id, text, {
        mode: "chat",
        effort: "high",
        context: caughtContext(caught.event),
      });
      if (!mounted.current) return;
      setDraft("");
      dispatch({ type: "message", message: body.message });
      dispatch({ type: "run", run: body.run });
      onChanged();
      void stream(caught.thread.thread_id, body.message.created_at ?? null);
    } catch (problem) {
      if (mounted.current) setChatError(errorMessage(problem));
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function stopCaught() {
    if (!caught) return;
    try {
      await api.chatCancel(caught.thread.thread_id);
      onChanged();
    } catch (problem) {
      setChatError(errorMessage(problem));
    }
  }

  function backToList() {
    streamAbort.current?.abort();
    setCaught(null);
    setChatError(null);
    setDraft("");
    dispatch({ type: "reset", messages: [], run: null });
    void load(false);
  }

  if (caught) {
    return (
      <aside
        className="alan-caught-rail alan-caught-rail-chat"
        aria-label={t("caughtTitle")}
      >
        <header className="alan-caught-chat-head">
          <button
            type="button"
            className="alan-caught-back"
            aria-label={t("caughtBack")}
            onClick={backToList}
          >
            <span aria-hidden="true">←</span>
          </button>
          <div className="alan-caught-chat-title">
            <p className="alan-caught-eyebrow">{t("caughtLive")}</p>
            <h2 ref={chatTitleRef} tabIndex={-1}>
              {t("caughtTitle")}
            </h2>
            <p className="alan-caught-subject">
              {headlineOf(caught.event)}
            </p>
          </div>
          <button
            type="button"
            className="alan-caught-open-full"
            onClick={() => onOpenThread(caught.thread.thread_id, t("caughtTitle"))}
          >
            {t("caughtOpenFull")}
          </button>
        </header>

        <div
          ref={logRef}
          className="alan-caught-log"
          role="log"
          aria-live="polite"
          aria-label={t("caughtTitle")}
        >
          {chat.messages.map((message) => (
            <CaughtBubble key={message.message_id} message={message} />
          ))}
          {running ? (
            <p className="alan-caught-thinking" role="status">
              <span className="alan-caught-typing" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              {t("caughtThinking")}
            </p>
          ) : null}
          {!running && chat.messages.length <= 1 ? (
            <div
              className="alan-caught-suggestions"
              aria-label="Suggested next steps"
            >
              {caughtSuggestions(domainOf(caught.event)).map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  onClick={() => {
                    setDraft(suggestion);
                    composerRef.current?.focus();
                  }}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          ) : null}
          {chatError ? (
            <p className="alan-caught-inline-error" role="alert">
              {chatError}
            </p>
          ) : null}
        </div>

        <form
          className="alan-caught-composer"
          onSubmit={(event) => {
            event.preventDefault();
            void sendCaught();
          }}
        >
          <textarea
            ref={composerRef}
            rows={2}
            value={draft}
            placeholder={t("caughtAsk")}
            aria-label={t("caughtAsk")}
            disabled={running}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void sendCaught();
              }
            }}
          />
          {running ? (
            <button
              type="button"
              className="alan-caught-stop"
              onClick={() => void stopCaught()}
            >
              {t("agentStop")}
            </button>
          ) : (
            <button
              type="submit"
              className="alan-caught-send"
              aria-label={t("send")}
              disabled={!draft.trim() || busy}
            >
              ↑
            </button>
          )}
        </form>
        <p className="alan-caught-disclaimer">{t("caughtDisclaimer")}</p>
      </aside>
    );
  }

  const cards = groupCaughtEvents(events).slice(0, MAX_CARDS);

  return (
    <aside className="alan-caught-rail" aria-label={t("caughtTitle")}>
      {toast ? (
        <div className="alan-caught-toast" role="status">
          <button
            type="button"
            className="alan-caught-toast-main"
            onClick={() => void openCaught(toast.event)}
          >
            <span className="alan-caught-toast-dot" aria-hidden="true" />
            <span className="alan-caught-toast-copy">
              <strong>
                {caughtFreshness(toast.event.occurred_at) === "fresh"
                  ? t("caughtJustNow")
                  : t("caughtRecently")}
              </strong>
              <span>{headlineOf(toast.event)}</span>
            </span>
            {toast.count > 1 ? (
              <span className="alan-caught-toast-count">
                +{toast.count - 1}
              </span>
            ) : null}
          </button>
          <button
            type="button"
            className="alan-caught-toast-close"
            aria-label={t("caughtDismiss")}
            onClick={dismissToast}
          >
            ×
          </button>
        </div>
      ) : null}

      <header className="alan-caught-head">
        <p className="alan-caught-eyebrow">
          <span className="alan-caught-live" aria-hidden="true" />
          {t("caughtLive")}
        </p>
        <div className="alan-caught-title-row">
          <h2>{t("caughtTitle")}</h2>
          {events.length > 0 ? (
            <span className="alan-caught-count">{events.length}</span>
          ) : null}
        </div>
        <p className="alan-caught-lede">{t("caughtLede")}</p>
      </header>

      {chatError ? (
        <p className="alan-caught-inline-error" role="alert">
          {chatError}
        </p>
      ) : null}

      {loading && events.length === 0 ? (
        <div className="alan-caught-skeleton" aria-label={t("caughtLoading")}>
          <span />
          <span />
          <span />
        </div>
      ) : null}

      {!loading && error && events.length === 0 ? (
        <div className="alan-caught-empty alan-caught-error">
          <p>{t("caughtError")}</p>
          <button
            type="button"
            className="alan-caught-refresh"
            onClick={() => void load(true, true)}
            disabled={checking}
          >
            {t("caughtRetry")}
          </button>
        </div>
      ) : null}

      {!loading && !error && events.length === 0 ? (
        <div className="alan-caught-empty">
          <h3>{t("caughtOnLookout")}</h3>
          <p>{t("caughtNothing")}</p>
          <div className="alan-caught-tiles">
            <figure className="alan-caught-tile">
              <AttendanceVignette />
              <figcaption>Absences</figcaption>
            </figure>
            <figure className="alan-caught-tile">
              <ClinicVignette />
              <figcaption>Clinic</figcaption>
            </figure>
            <figure className="alan-caught-tile">
              <GradingVignette />
              <figcaption>Grading</figcaption>
            </figure>
          </div>
          <p className="alan-caught-watching">{t("caughtWatching")}</p>
          <button
            type="button"
            className="alan-caught-refresh"
            onClick={() => void load(true, true)}
            disabled={checking}
          >
            {checking ? t("caughtLoading") : t("caughtAgain")}
          </button>
        </div>
      ) : null}

      {cards.length > 0 ? (
        <ul className="alan-caught-list">
          {cards.map((group) => {
            const { event, count, events: grouped } = group;
            const status = caughtStatus(event);
            const domain = domainOf(event);
            const isUnseen = grouped.some((item) =>
              unseenIds.has(item.event_id),
            );
            const opening = openingId === event.event_id;
            return (
              <li key={event.event_id}>
                <button
                  type="button"
                  className={`alan-caught-card${
                    isUnseen ? " is-unseen" : ""
                  } tone-${event.tone ?? status.tone}`}
                  onClick={() => void openCaught(event)}
                  aria-busy={opening}
                  disabled={openingId !== null}
                >
                  <span className="alan-caught-card-top">
                    <span
                      className={`alan-caught-glyph alan-caught-glyph-${domain}`}
                      aria-hidden="true"
                    >
                      <CaughtGlyph domain={domain} />
                    </span>
                    <span className="alan-caught-meta">
                      <span className="alan-caught-time">
                        {relativeTime(event.occurred_at)}
                      </span>
                      <span
                        className={`alan-caught-chip is-${status.tone}`}
                      >
                        {opening ? t("caughtOpening") : status.label}
                      </span>
                      {count > 1 ? (
                        <span className="alan-caught-chip is-neutral">
                          +{count - 1}
                        </span>
                      ) : null}
                    </span>
                    {isUnseen ? (
                      <span
                        className="alan-caught-unread"
                        aria-label={t("caughtUnread")}
                      />
                    ) : null}
                  </span>
                  <strong className="alan-caught-card-headline">
                    {headlineOf(event)}
                  </strong>
                  <span className="alan-caught-card-detail">
                    {detailOf(event)}
                  </span>
                  <span className="alan-caught-card-cta">
                    {t("caughtAskIt")}
                    <span aria-hidden="true">→</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}

      {cards.length > 0 ? (
        <footer className="alan-caught-foot">
          <button type="button" onClick={onOpenPulse}>
            {t("caughtSeeAll")}
            {events.length > cards.length ? ` · ${events.length}` : ""}
          </button>
        </footer>
      ) : null}
    </aside>
  );
}

function CaughtBubble({ message }: { message: ChatMessage }) {
  const { t } = useLocale();
  const refusal = refusalOf(message);
  const isUser = message.role === "user";
  return (
    <article
      className={`alan-caught-bubble${isUser ? " is-user" : " is-alan"}`}
      dir="auto"
    >
      <span className="alan-caught-speaker">
        {isUser ? t("speakerYou") : t("speakerAlan")}
      </span>
      {refusal ? (
        <RefusalNotice pill={refusal} content={message.content} />
      ) : (
        <p>{message.content}</p>
      )}
    </article>
  );
}

const GLYPH_PATHS: Record<CaughtDomain, string[]> = {
  clinic: ["M12 4v16", "M4 12h16"],
  grading: ["M7 3h7l4 4v14H7z", "M14 3v5h5", "M10 13h5", "M10 17h5"],
  attendance: ["M5 5h14v15H5z", "M8 3v4", "M16 3v4", "M8.5 12.5l2.5 2.5 4.5-5"],
  family: ["M4 5h16v11H9l-4 4z", "M8 9h8", "M8 12h5"],
  approvals: ["M6 4h12v9H6z", "M9 8l2 2 4-4", "M8 17h8", "M10 21h4"],
  connector: ["M9 15l6-6", "M7 17l-1 1a3 3 0 004 4l2-2", "M17 7l1-1a3 3 0 00-4-4l-2 2"],
  policy: ["M5 4h6a2 2 0 012 2v15a2 2 0 00-2-2H5z", "M19 4h-3a2 2 0 00-2 2v15a2 2 0 012-2h3z"],
  general: ["M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"],
};

function CaughtGlyph({ domain }: { domain: CaughtDomain }) {
  const paths = GLYPH_PATHS[domain] ?? GLYPH_PATHS.general;
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" aria-hidden="true">
      {paths.map((path) => (
        <path
          key={path}
          d={path}
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      ))}
    </svg>
  );
}

function AttendanceVignette() {
  return (
    <svg viewBox="0 0 120 88" role="img" aria-label="Attendance watch">
      <circle cx="92" cy="20" r="8" fill="var(--agent-amber)" opacity="0.28" />
      <path
        d="M26 74V45c0-8 6-14 14-14h40c8 0 14 6 14 14v29"
        fill="none"
        stroke="var(--agent-muted)"
        strokeWidth="1.6"
        opacity="0.7"
      />
      <path
        d="M42 74V54c0-5 3-8 8-8h20c5 0 8 3 8 8v20"
        fill="none"
        stroke="var(--agent-sage)"
        strokeWidth="1.6"
      />
      <path d="M26 74h68" stroke="var(--agent-muted)" strokeWidth="1.6" opacity="0.5" />
      <circle cx="88" cy="66" r="11" fill="var(--agent-surface)" stroke="var(--agent-sage)" strokeWidth="1.6" />
      <path d="M83 66l3.5 3.5L94 62" fill="none" stroke="var(--agent-sage)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function ClinicVignette() {
  return (
    <svg viewBox="0 0 120 88" role="img" aria-label="Clinic watch">
      <path
        d="M34 40h52a7 7 0 017 7v20a7 7 0 01-7 7H34a7 7 0 01-7-7V47a7 7 0 017-7z"
        fill="none"
        stroke="var(--agent-muted)"
        strokeWidth="1.6"
        opacity="0.7"
      />
      <path
        d="M50 40v-6a5 5 0 015-5h10a5 5 0 015 5v6"
        fill="none"
        stroke="var(--agent-muted)"
        strokeWidth="1.6"
        opacity="0.7"
      />
      <path d="M60 50v18M51 59h18" stroke="var(--agent-sage)" strokeWidth="2" strokeLinecap="round" />
      <path
        d="M18 78h18l5-9 7 16 5-7h32"
        fill="none"
        stroke="var(--agent-amber)"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        opacity="0.8"
      />
    </svg>
  );
}

function GradingVignette() {
  return (
    <svg viewBox="0 0 120 88" role="img" aria-label="Grading watch">
      <rect x="34" y="18" width="36" height="46" rx="5" fill="none" stroke="var(--agent-muted)" strokeWidth="1.5" opacity="0.45" transform="rotate(-7 52 41)" />
      <rect x="44" y="24" width="38" height="48" rx="5" fill="var(--agent-surface)" stroke="var(--agent-muted)" strokeWidth="1.6" opacity="0.9" />
      <path d="M53 37h20M53 45h20M53 53h12" stroke="var(--agent-muted)" strokeWidth="1.5" strokeLinecap="round" opacity="0.65" />
      <circle cx="86" cy="66" r="11" fill="var(--agent-surface)" stroke="var(--agent-amber)" strokeWidth="1.6" />
      <path d="M81 66l3.5 3.5L92 62" fill="none" stroke="var(--agent-amber)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
