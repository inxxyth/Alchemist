// One transcript entry: the answer's typed blocks, its grounded sentence, its
// evidence pills, or the typed refusal / cancellation card. A refusal is never
// rendered as prose that could be mistaken for an answer.

import { useEffect, useRef, useState } from "react";
import type { ChatMessage } from "../../lib/chat";
import {
  cancelledOf,
  clarificationOf,
  formatAsOf,
  pillLabel,
  refusalOf,
} from "../../lib/chat";
import type { MessageKey } from "../../lib/branding";
import { speak } from "../../lib/voice";
import { useLocale } from "../LocaleProvider";
import { AnswerBlocks } from "./AnswerBlocks";

function speakerKey(role: string): MessageKey {
  if (role === "user") return "speakerYou";
  if (role === "tool") return "speakerTool";
  if (role === "system") return "speakerSystem";
  return "speakerAlan";
}

export function MessageBubble({ message }: { message: ChatMessage }) {
  const { locale, t } = useLocale();
  const [reading, setReading] = useState(false);
  const stopReading = useRef<(() => void) | null>(null);

  useEffect(
    () => () => {
      stopReading.current?.();
      stopReading.current = null;
    },
    [],
  );

  // Escape is the keyboard barge-in for the explicit read-aloud. Mute/Stop in
  // the voice controls stop it through the shared speech bus.
  useEffect(() => {
    if (!reading) return undefined;
    const handler = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      stopReading.current?.();
      stopReading.current = null;
      setReading(false);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [reading]);

  function toggleReading() {
    if (reading) {
      stopReading.current?.();
      stopReading.current = null;
      setReading(false);
      return;
    }
    if (!message.content) return;
    setReading(true);
    stopReading.current = speak(message.content, locale, () => {
      stopReading.current = null;
      setReading(false);
    });
  }
  const refusal = refusalOf(message);
  const cancelled = cancelledOf(message);
  const clarification = clarificationOf(message);
  const pills = message.evidence.filter(
    (pill) => !["refusal", "cancelled", "clarification"].includes(pill.kind),
  );

  return (
    <article
      className={`alan-message alan-message-${message.role}`}
      data-testid="alan-message"
      data-message-id={message.message_id}
    >
      <header className="alan-message-meta">
        <span>{t(speakerKey(message.role))}</span>
        {message.created_at ? (
          <time dateTime={message.created_at}>
            {formatAsOf(message.created_at)}
          </time>
        ) : null}
      </header>

      {refusal ? (
        <div className="alan-refusal" data-testid="alan-refusal" role="note">
          <strong>{refusal.code ?? "NO_EVIDENCE"}</strong>
          <span dir="auto">{refusal.reason ?? t("refusalNoEvidence")}</span>
        </div>
      ) : cancelled ? (
        <p className="alan-cancelled" data-testid="alan-cancelled" dir="auto">
          {cancelled.reason ?? t("cancelledByYou")}
        </p>
      ) : clarification ? (
        <div
          className="alan-clarify"
          data-testid="alan-clarify"
          role="note"
          dir="auto"
        >
          <strong>{t("statusNeedsInput")}</strong>
          <span>{clarification.reason ?? message.content}</span>
        </div>
      ) : (
        <>
          <AnswerBlocks message={message} />
          {message.content ? (
            <p className="alan-message-caption" dir="auto">
              {message.content}
            </p>
          ) : null}
        </>
      )}

      {message.role === "assistant" && message.content ? (
        <button
          type="button"
          className="btn btn-ghost alan-read-answer"
          data-testid="alan-read-answer"
          aria-pressed={reading}
          onClick={toggleReading}
        >
          {reading ? t("stopReading") : t("readAnswer")}
        </button>
      ) : null}

      {pills.length > 0 ? (
        <ul className="alan-pills" aria-label={t("evidenceForAnswer")}>
          {pills.map((pill, index) => (
            <li
              key={`${pill.kind}-${pill.clause_id ?? pill.grade_level ?? index}-${index}`}
              className={`alan-pill alan-pill-${pill.kind}`}
            >
              <span className="alan-pill-label">
                {pillLabel(pill, locale)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}
