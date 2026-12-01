// Composer. Ctrl/Cmd+Enter sends; Enter adds a line. Push-to-talk is wired to
// the Day 19 voice control; typing is always available, including while the
// answer is being spoken.

import type { ChatMessage } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";
import { MicButton } from "../plugin/MicButton";

export function Composer({
  value,
  onChange,
  onSend,
  onCancel,
  onRedirect,
  disabled = false,
  running = false,
  error = null,
  voiceThreadId = null,
  runStatus = null,
  lastAnswer = null,
  onVoiceTranscript,
  onVoiceStop,
}: {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onCancel: () => void;
  onRedirect?: () => void;
  disabled?: boolean;
  running?: boolean;
  error?: string | null;
  voiceThreadId?: string | null;
  runStatus?: string | null;
  lastAnswer?: ChatMessage | null;
  onVoiceTranscript?: (text: string) => Promise<void>;
  onVoiceStop?: () => void;
}) {
  const { t } = useLocale();
  const canSend = !disabled && value.trim().length > 0;

  return (
    <form
      className="alan-composer"
      data-testid="alan-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSend) onSend();
      }}
    >
      <label className="alan-composer-label" htmlFor="alan-composer-input">
        {t("askAlan")}
      </label>
      <textarea
        id="alan-composer-input"
        className="alan-composer-input"
        rows={3}
        value={value}
        placeholder={t("composerPlaceholder")}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            if (canSend) onSend();
          }
        }}
      />
      <div className="alan-composer-actions">
        <MicButton
          threadId={voiceThreadId}
          runStatus={runStatus}
          lastAnswer={lastAnswer}
          disabled={disabled}
          onTranscript={onVoiceTranscript ?? (async () => undefined)}
          onStop={onVoiceStop ?? (() => undefined)}
        />
        <button type="submit" className="btn" disabled={!canSend}>
          {t("send")}
        </button>
        {running ? (
          <button type="button" className="btn btn-ghost" onClick={onCancel}>
            {t("stop")}
          </button>
        ) : null}
        {running && canSend && onRedirect ? (
          <button type="button" className="btn" onClick={onRedirect}>
            {t("redirect")}
          </button>
        ) : null}
      </div>
      {error ? (
        <p className="alan-composer-error" role="alert">
          {error}
        </p>
      ) : null}
      <p className="muted alan-composer-note">{t("voiceNote")}</p>
    </form>
  );
}
