// Composer. Ctrl/Cmd+Enter sends; Enter adds a line. The microphone stays a
// seam (voice ships on Days 19–21) and a running answer can be stopped.

import { ALAN_VOICE_SEAM } from "../../lib/plugin";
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
        Ask Alan
      </label>
      <textarea
        id="alan-composer-input"
        className="alan-composer-input"
        rows={3}
        value={value}
        placeholder="Ask about the roster, attendance or a policy risk type. Ctrl/Cmd+Enter sends."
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
          Send
        </button>
        {running ? (
          <button type="button" className="btn btn-ghost" onClick={onCancel}>
            Stop
          </button>
        ) : null}
      </div>
      {error ? (
        <p className="alan-composer-error" role="alert">
          {error}
        </p>
      ) : null}
      <p className="muted alan-composer-note">{ALAN_VOICE_SEAM}</p>
    </form>
  );
}
