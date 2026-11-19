// Evidence rail: every pill for the latest answer, with source, clause, row
// count, as-of and the loaded pack version. A message without evidence says so
// instead of showing an empty panel.

import type { ChatMessage } from "../../lib/chat";
import { pillDetail, pillLabel } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";
import { EmptyState } from "../Ui";

export function EvidenceRail({ message }: { message: ChatMessage | null }) {
  const { locale, t } = useLocale();
  if (!message || message.evidence.length === 0) {
    return (
      <EmptyState
        title={t("noEvidenceTitle")}
        detail={t("noEvidenceDetail")}
      />
    );
  }

  return (
    <div className="alan-evidence" data-testid="alan-evidence">
      <ul className="alan-evidence-list">
        {message.evidence.map((pill, index) => (
          <li
            key={`${pill.kind}-${pill.clause_id ?? pill.grade_level ?? index}-${index}`}
            className={`alan-pill alan-pill-${pill.kind}`}
          >
            <span className="alan-pill-label">
              {pillLabel(pill, locale)}
            </span>
            <span className="alan-pill-detail">
              {pillDetail(pill, locale)}
            </span>
            {pill.reason ? (
              <span className="alan-pill-reason">{pill.reason}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
