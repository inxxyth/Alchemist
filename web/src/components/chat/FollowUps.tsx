// Deterministic follow-up prompts.
//
// The suggestions are a function of the intent that just ran; they are not
// model output. Choosing one sends an ordinary new message through the same
// chat path, so the usual evidence and approval rules still apply.

import type { MessageKey } from "../../lib/branding";
import { followUpKeysFor, type ChatRun, type FollowUpKey } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";

const PROMPT_KEYS: Record<FollowUpKey, MessageKey> = {
  clinic: "followUpClinic",
  attendance: "followUpAttendance",
  staffing: "followUpStaffing",
  grading: "followUpGrading",
  brief: "followUpBrief",
  approvals: "followUpApprovals",
  roi: "followUpRoi",
};

export function FollowUps({
  run,
  disabled,
  onSelect,
}: {
  run: ChatRun | null | undefined;
  disabled: boolean;
  onSelect: (prompt: string) => void;
}) {
  const { t } = useLocale();
  const keys = followUpKeysFor(run?.intent);
  if (keys.length === 0) return null;
  return (
    <section
      className="alan-followups"
      data-testid="alan-followups"
      aria-label={t("followUpsHeading")}
    >
      <h3>{t("followUpsHeading")}</h3>
      <div className="alan-followup-buttons">
        {keys.map((key) => {
          const prompt = t(PROMPT_KEYS[key]);
          return (
            <button
              key={key}
              type="button"
              className="btn btn-ghost"
              disabled={disabled}
              onClick={() => onSelect(prompt)}
            >
              {prompt}
            </button>
          );
        })}
      </div>
    </section>
  );
}
