// A refusal is still an answer. This card says what Alan could not do, what is
// missing, and what the principal can try next. The machine code is kept in a
// data attribute for support and tests; it is never the headline.

import type { EvidencePill } from "../../lib/chat";
import { useLocale } from "../LocaleProvider";

const TECHNICAL = /(admissible evidence|refusing before|no evidence source|traceback|exception|unknown intent|payload)/i;

export function RefusalNotice({
  pill,
  content,
}: {
  pill: EvidencePill;
  content?: string;
}) {
  const { locale, t } = useLocale();
  const arabic = locale === "ar";
  const title = (pill.title ?? "").trim() || t("refusalTitle");
  const rawReason = (pill.reason ?? "").trim();
  const rawContent = (content ?? "").trim();
  // Old persisted messages can carry the pre-fix tool sentence in either the
  // pill or the message body. Never show that again: fall back to the plain
  // product copy instead.
  const reason =
    (pill.title && rawReason) ||
    (rawReason && !TECHNICAL.test(rawReason) ? rawReason : "") ||
    (rawContent && !TECHNICAL.test(rawContent) ? rawContent : "") ||
    t("refusalFallback");
  const serverTry = Array.isArray(pill.try_next)
    ? pill.try_next.filter(
        (item): item is string => typeof item === "string" && item.trim().length > 0,
      )
    : [];
  const tryNext = arabic
    ? [t("refusalTryOne"), t("refusalTryTwo")]
    : serverTry.length > 0
      ? serverTry
      : [t("refusalTryOne"), t("refusalTryTwo")];

  return (
    <div
      className="alan-refusal"
      data-testid="alan-refusal"
      data-refusal-code={pill.code ?? "NO_EVIDENCE"}
      role="note"
    >
      <strong>{title}</strong>
      <span className="alan-refusal-reason" dir="auto">
        {reason}
      </span>
      <div className="alan-refusal-next">
        <span>{t("refusalTry")}</span>
        <ul>
          {tryNext.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}
