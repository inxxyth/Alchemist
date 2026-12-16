// Proactive alerts, Alan-style (redesigned 2026-12-12, owner request).
//
// The old right-hand "Proactive · live" rail is gone. Now:
//   1. when something new is caught, a glassy popup glides in at the
//      top-center of the page;
//   2. clicking it opens a brand-new Alan session (the main chat) whose
//      first message is that proactive message;
//   3. ignoring it (close button or timeout) marks the events seen and
//      tucks them into a small glass pill, bottom corner — one tap opens
//      the Pulse drawer, the safe place where caught things are kept.
//
// Polling is unchanged: only while the tab is visible, so a sleeping tab
// spends nothing. Cards here remain notifications, never actions — the
// session they open is an ordinary read/propose chat turn.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client";
import type { AgentPulseEvent } from "../../lib/agentHome";
import {
  caughtFreshness,
  headlineOf,
  isVisible,
  markEventsSeen,
  readSeenEvents,
  unseenEvents,
} from "../../lib/caught";
import { useLocale } from "../LocaleProvider";

const POLL_MS = 25_000;
const TOAST_MS = 9_000;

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
  const [toast, setToast] = useState<{
    event: AgentPulseEvent;
    count: number;
  } | null>(null);
  const [openingId, setOpeningId] = useState<number | null>(null);
  const seenRef = useRef<Set<number>>(new Set());
  const eventsRef = useRef<AgentPulseEvent[]>([]);
  const onChangedRef = useRef(onChanged);
  const mounted = useRef(true);

  const events = useMemo(
    () => (pulse ?? []).filter(isVisible),
    [pulse],
  );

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
  }, []);

  const dismissToast = useCallback(() => {
    // Ignored popups are stored, not dropped: marking seen persists them
    // (localStorage via markEventsSeen) and the pill below keeps them
    // one tap away in the Pulse drawer.
    const fresh = unseenEvents(eventsRef.current, seenRef.current);
    markSeenIds(fresh.map((event) => event.event_id));
    setToast(null);
  }, [markSeenIds]);

  const load = useCallback(async (announce: boolean) => {
    try {
      const result = await api.agentPulse(50);
      if (!mounted.current) return;
      const visible = (result.events ?? []).filter(isVisible);
      setPulse(visible);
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
            // Keep the header's Pulse badge in step without polling the
            // whole home payload on every tick.
            onChangedRef.current();
          }
        }
      }
    } catch {
      // Quiet by design: the popup layer must never shout about its own
      // plumbing. The next poll retries.
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    seenRef.current = readSeenEvents();
    void load(true);
    return () => {
      mounted.current = false;
    };
  }, [load]);

  useEffect(() => {
    const refresh = () => {
      if (document.visibilityState === "visible") {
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

  // Click = a new Alan session whose first message is the proactive one.
  // The caught thread on the server already starts with that message, so
  // opening it in the main chat is exactly "new session, proactive first".
  const openInSession = useCallback(
    async (event: AgentPulseEvent) => {
      setOpeningId(event.event_id);
      markSeenIds([event.event_id]);
      setToast(null);
      try {
        const result = await api.agentCaughtThread(event.event_id);
        if (!mounted.current) return;
        onOpenThread(result.thread.thread_id, headlineOf(event));
      } catch {
        if (mounted.current) {
          // Put the popup back so the user can tap again.
          setToast({ event, count: 1 });
        }
      } finally {
        if (mounted.current) setOpeningId(null);
      }
    },
    [markSeenIds, onOpenThread],
  );

  if (toast) {
    return (
      <div className="alan-caught-toast" role="status">
        <button
          type="button"
          className="alan-caught-toast-main"
          onClick={() => void openInSession(toast.event)}
          aria-busy={openingId === toast.event.event_id}
          disabled={openingId !== null}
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
            <span className="alan-caught-toast-count">+{toast.count - 1}</span>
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
    );
  }

  if (events.length > 0) {
    return (
      <button
        type="button"
        className="alan-caught-stored"
        onClick={onOpenPulse}
      >
        <span className="alan-caught-stored-dot" aria-hidden="true" />
        {t("caughtStored", { count: events.length })}
      </button>
    );
  }

  return null;
}
