// Composer. Ctrl/Cmd+Enter sends; Enter adds a line. The microphone stays a
// seam (voice ships on Days 19–21) and a running answer can be stopped.

import { useLocale } from "../LocaleProvider";
import { MicButton } from "../plugin/MicButton";

export function Composer({
  value,
  onChange,
  onSend,
  onCancel,
  disabled = false,
  running = false,
  error = null,
}: {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onCancel: () => void;
  disabled?: boolean;
  running?: boolean;
  error?: string | null;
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
        <MicButton />
        <button type="submit" className="btn" disabled={!canSend}>
          {t("send")}
        </button>
        {running ? (
          <button type="button" className="btn btn-ghost" onClick={onCancel}>
            {t("stop")}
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
