// One transcript entry: the answer's typed blocks, its grounded sentence, its
// evidence pills, or the typed refusal / cancellation card. A refusal is never
// rendered as prose that could be mistaken for an answer.

import type { ChatMessage } from "../../lib/chat";
import {
  cancelledOf,
  formatAsOf,
  pillLabel,
  refusalOf,
} from "../../lib/chat";
import { AnswerBlocks } from "./AnswerBlocks";

function speaker(role: string): string {
  if (role === "user") return "You";
  if (role === "tool") return "Tool";
  if (role === "system") return "System";
  return "Alan";
}

export function MessageBubble({ message }: { message: ChatMessage }) {
  const refusal = refusalOf(message);
  const cancelled = cancelledOf(message);
  const pills = message.evidence.filter(
    (pill) => pill.kind !== "refusal" && pill.kind !== "cancelled",
  );

  return (
    <article
      className={`alan-message alan-message-${message.role}`}
      data-testid="alan-message"
      data-message-id={message.message_id}
    >
      <header className="alan-message-meta">
        <span>{speaker(message.role)}</span>
        {message.created_at ? (
          <time dateTime={message.created_at}>
            {formatAsOf(message.created_at)}
          </time>
        ) : null}
      </header>

      {refusal ? (
        <div className="alan-refusal" data-testid="alan-refusal" role="note">
          <strong>{refusal.code ?? "NO_EVIDENCE"}</strong>
          <span>{refusal.reason ?? "No admissible evidence for this question."}</span>
        </div>
      ) : cancelled ? (
        <p className="alan-cancelled" data-testid="alan-cancelled">
          {cancelled.reason ?? "Stopped by you."}
        </p>
      ) : (
        <>
          <AnswerBlocks message={message} />
          {message.content ? (
            <p className="alan-message-caption">{message.content}</p>
          ) : null}
        </>
      )}

      {pills.length > 0 ? (
        <ul className="alan-pills" aria-label="Evidence for this answer">
          {pills.map((pill, index) => (
            <li
              key={`${pill.kind}-${pill.clause_id ?? pill.grade_level ?? index}-${index}`}
              className={`alan-pill alan-pill-${pill.kind}`}
            >
              <span className="alan-pill-label">{pillLabel(pill)}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}
