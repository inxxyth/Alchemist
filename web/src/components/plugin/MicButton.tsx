// Push-to-talk seam. Day 1 is a visible state machine only: no getUserMedia,
// no audio buffer, no network call. The labels are the UI contract in
// PLAN §11.3 / CONNECTORS-VOICE §5.1 and are pinned by `lib/plugin.test.ts`.

import { useState } from "react";
import { MIC_LABELS, micStatusText, nextMicState, type MicState } from "../../lib/plugin";

export function MicButton() {
  const [state, setState] = useState<MicState>("idle");
  return (
    <div className="alan-mic">
      <button
        type="button"
        className={`btn btn-ghost alan-mic-button alan-mic-${state}`}
        onClick={() => setState(nextMicState(state))}
        aria-label={`Microphone: ${MIC_LABELS[state]}. Cycles the push-to-talk state.`}
      >
        <span className={`alan-mic-dot alan-mic-dot-${state}`} aria-hidden="true" />
        {MIC_LABELS[state]}
      </button>
      <span className="muted alan-mic-status" role="status" aria-live="polite">
        {micStatusText(state)}
      </span>
    </div>
  );
}
