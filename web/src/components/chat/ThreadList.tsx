// Conversation list. Keyboard-native buttons, one selected thread at a time.
// No data fetching here: the panel owns the API calls.

import type { ChatThread } from "../../lib/chat";
import { formatAsOf, threadLabel } from "../../lib/chat";

export function ThreadList({
  threads,
  activeId,
  onSelect,
  onNew,
  busy = false,
}: {
  threads: ChatThread[];
  activeId: string | null;
  onSelect: (threadId: string) => void;
  onNew: () => void;
  busy?: boolean;
}) {
  return (
    <div className="alan-threads" data-testid="alan-thread-list">
      <div className="alan-threads-head">
        <h2>Conversations</h2>
        <button
          type="button"
          className="btn btn-ghost"
          onClick={onNew}
          disabled={busy}
        >
          New conversation
        </button>
      </div>

      {threads.length === 0 ? (
        <p className="muted">
          No conversations yet. Start one to ask about the roster, attendance or
          a policy risk type.
        </p>
      ) : (
        <ul className="alan-thread-list" aria-label="Conversations">
          {threads.map((thread) => {
            const selected = thread.thread_id === activeId;
            return (
              <li key={thread.thread_id}>
                <button
                  type="button"
                  className={`alan-thread${selected ? " active" : ""}`}
                  aria-current={selected ? "true" : undefined}
                  onClick={() => onSelect(thread.thread_id)}
                  data-testid="alan-thread"
                >
                  <span className="alan-thread-title">{threadLabel(thread)}</span>
                  <span className="alan-thread-meta">
                    {thread.last_message_at
                      ? formatAsOf(thread.last_message_at)
                      : "No messages"}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
