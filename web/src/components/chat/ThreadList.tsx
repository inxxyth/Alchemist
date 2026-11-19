// Conversation list. Keyboard-native buttons, one selected thread at a time.
// No data fetching here: the panel owns the API calls.

import type { ChatThread } from "../../lib/chat";
import { formatAsOf } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";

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
  const { t } = useLocale();
  return (
    <div className="alan-threads" data-testid="alan-thread-list">
      <div className="alan-threads-head">
        <h2>{t("conversationsHeading")}</h2>
        <button
          type="button"
          className="btn btn-ghost"
          onClick={onNew}
          disabled={busy}
        >
          {t("newConversation")}
        </button>
      </div>

      {threads.length === 0 ? (
        <p className="muted">{t("noConversations")}</p>
      ) : (
        <ul className="alan-thread-list" aria-label={t("conversationsAria")}>
          {threads.map((thread) => {
            const selected = thread.thread_id === activeId;
            const title = (thread.title ?? "").trim() || t("newConversation");
            return (
              <li key={thread.thread_id}>
                <button
                  type="button"
                  className={`alan-thread${selected ? " active" : ""}`}
                  aria-current={selected ? "true" : undefined}
                  onClick={() => onSelect(thread.thread_id)}
                  data-testid="alan-thread"
                >
                  <span className="alan-thread-title">{title}</span>
                  <span className="alan-thread-meta">
                    {thread.last_message_at
                      ? formatAsOf(thread.last_message_at)
                      : t("noMessagesYet")}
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
