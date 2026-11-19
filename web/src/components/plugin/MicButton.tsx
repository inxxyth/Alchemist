// Push-to-talk seam. Day 1 is a visible state machine only: no getUserMedia,
// no audio buffer, no network call. The labels are the UI contract in
// PLAN §11.3 / CONNECTORS-VOICE §5.1 and are pinned by `lib/plugin.test.ts`;
// the displayed copy is localized from `lib/branding.ts`.

import { useState } from "react";
import type { MessageKey } from "../../lib/branding";
import { nextMicState, type MicState } from "../../lib/plugin";
import { useLocale } from "../LocaleProvider";

const MIC_KEYS: Record<MicState, MessageKey> = {
  idle: "micIdle",
  listening: "micListening",
  thinking: "micThinking",
  speaking: "micSpeaking",
  muted: "micMuted",
};

export function MicButton() {
  const { t } = useLocale();
  const [state, setState] = useState<MicState>("idle");
  const label = t(MIC_KEYS[state]);
  return (
    <div className="alan-mic">
      <button
        type="button"
        className={`btn btn-ghost alan-mic-button alan-mic-${state}`}
        onClick={() => setState(nextMicState(state))}
        aria-label={t("micAria", { state: label })}
      >
        <span className={`alan-mic-dot alan-mic-dot-${state}`} aria-hidden="true" />
        {label}
      </button>
      <span className="muted alan-mic-status" role="status" aria-live="polite">
        {t("micStatus", { state: label })}
      </span>
    </div>
  );
}
