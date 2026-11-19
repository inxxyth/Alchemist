// Evidence rail: every pill for the latest answer, with source, clause, row
// count, as-of and the loaded pack version. A message without evidence says so
// instead of showing an empty panel.

import type { ChatMessage, EvidencePill } from "../../lib/chat";
import { pillDetail, pillLabel } from "../../lib/chat";
import {
  clauseArabicLabel,
  clauseCaption,
  clauseEnglishLabel,
} from "../../lib/clause";
import { useLocale } from "../LocaleProvider";
import { EmptyState } from "../Ui";

function PolicyCaption({ pill }: { pill: EvidencePill }) {
  const { locale } = useLocale();
  const caption = clauseCaption({
    title: pill.policy_title,
    heading: pill.heading,
    title_ar: pill.title_ar,
    heading_ar: pill.heading_ar,
  });
  return (
    <span className="alan-pill-caption">
      <span className="alan-pill-caption-en">
        {caption.english || clauseEnglishLabel(locale)}
      </span>
      {caption.arabic ? (
        <span
          className="alan-pill-caption-ar"
          dir="rtl"
          lang="ar"
          data-testid="alan-evidence-clause-arabic"
        >
          {caption.arabic}
        </span>
      ) : (
        <span
          className="alan-pill-caption-missing"
          data-testid="alan-evidence-clause-arabic-missing"
        >
          {clauseArabicLabel(locale)}
        </span>
      )}
    </span>
  );
}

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
            {pill.kind === "policy" ? <PolicyCaption pill={pill} /> : null}
            {pill.reason ? (
              <span className="alan-pill-reason">{pill.reason}</span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
