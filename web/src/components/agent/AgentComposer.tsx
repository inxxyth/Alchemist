// Agent-first composer: one input, Chat/Cowork, reasoning profile, attachment
// and voice reveal. It posts through the ordinary chat API and never writes a
// school record or sends an external message.

import { useState } from "react";
import type { ChatMessage } from "../../lib/chat";
import type { AgentEffort, AgentMode } from "../../lib/agentHome";
import { useLocale } from "../LocaleProvider";
import { MicButton } from "../plugin/MicButton";

export interface AgentComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSend: () => void;
  onStop?: () => void;
  onRedirect?: () => void;
  mode: AgentMode;
  onMode: (mode: AgentMode) => void;
  effort: AgentEffort;
  onEffort: (effort: AgentEffort) => void;
  disabled?: boolean;
  running?: boolean;
  error?: string | null;
  voiceThreadId?: string | null;
  runStatus?: string | null;
  lastAnswer?: ChatMessage | null;
  onVoiceTranscript?: (text: string) => Promise<void>;
  onVoiceStop?: () => void;
  compact?: boolean;
}

const EFFORTS: readonly AgentEffort[] = ["quick", "high", "deep"];

export function AgentComposer({
  value,
  onChange,
  onSend,
  onStop,
  onRedirect,
  mode,
  onMode,
  effort,
  onEffort,
  disabled = false,
  running = false,
  error = null,
  voiceThreadId = null,
  runStatus = null,
  lastAnswer = null,
  onVoiceTranscript,
  onVoiceStop,
  compact = false,
}: AgentComposerProps) {
  const { t } = useLocale();
  const [attachNotice, setAttachNotice] = useState<string | null>(null);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const canSend = !disabled && value.trim().length > 0;

  function submit() {
    if (canSend) onSend();
  }

  return (
    <div
      className={`alan-agent-composer${compact ? " alan-agent-composer-compact" : ""}`}
      data-testid="agent-composer"
    >
      <div className="alan-agent-input-row">
        <button
          type="button"
          className="alan-agent-icon-button"
          aria-label="Attach a file"
          aria-describedby="alan-attachment-note"
          title="Attachments are not connected yet"
          disabled={disabled}
          onClick={() =>
            setAttachNotice(
              "File attachments are not connected yet. Veylora keeps this state " +
                "honest instead of pretending a file was uploaded; describe " +
                "the document or paste its contents for now.",
            )
          }
        >
          +
        </button>
        <textarea
          className="alan-agent-textarea"
          rows={compact ? 2 : 3}
          value={value}
          placeholder={t("agentComposerPlaceholder")}
          aria-label={t("agentComposerPlaceholder")}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              submit();
            }
          }}
        />
      </div>

      {attachNotice ? (
        <p
          className="alan-agent-note"
          id="alan-attachment-note"
          role="status"
        >
          {attachNotice}
        </p>
      ) : (
        <span id="alan-attachment-note" className="sr-only">
          File attachments are not connected yet.
        </span>
      )}

      <div className="alan-agent-composer-controls">
        <div className="alan-agent-mode" role="group" aria-label="Interaction mode">
          <button
            type="button"
            className={mode === "chat" ? "active" : ""}
            aria-pressed={mode === "chat"}
            onClick={() => onMode("chat")}
          >
            {t("agentChat")}
          </button>
          <button
            type="button"
            className={mode === "cowork" ? "active" : ""}
            aria-pressed={mode === "cowork"}
            onClick={() => onMode("cowork")}
          >
            {t("agentCowork")}
          </button>
        </div>

        <div className="alan-agent-composer-right">
          <label className="alan-agent-effort">
            <span className="sr-only">Reasoning profile</span>
            <select
              value={effort}
              aria-label="Reasoning profile"
              onChange={(event) => onEffort(event.target.value as AgentEffort)}
            >
              {EFFORTS.map((item) => (
                <option value={item} key={item}>
                  {item === "quick"
                    ? t("agentQuick")
                    : item === "deep"
                      ? t("agentDeep")
                      : t("agentHigh")}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="alan-agent-icon-button"
            aria-label="Voice"
            aria-pressed={voiceOpen}
            onClick={() => setVoiceOpen((open) => !open)}
          >
            ◉
          </button>
          <button
            type="button"
            className="alan-agent-send"
            aria-label={running ? t("agentStop") : t("send")}
            disabled={!running && !canSend}
            onClick={running ? onStop : submit}
          >
            {running ? "■" : "↑"}
          </button>
          {running && canSend && onRedirect ? (
            <button
              type="button"
              className="alan-agent-redirect"
              onClick={onRedirect}
            >
              {t("agentRedirect")}
            </button>
          ) : null}
        </div>
      </div>

      {voiceOpen ? (
        <div className="alan-agent-voice">
          <MicButton
            threadId={voiceThreadId}
            runStatus={runStatus}
            lastAnswer={lastAnswer}
            disabled={disabled}
            onTranscript={onVoiceTranscript ?? (async () => undefined)}
            onStop={onVoiceStop ?? (() => undefined)}
          />
        </div>
      ) : null}
      {error ? (
        <p className="alan-agent-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}
