import {
  direction,
  fitText,
  formatDateGST,
  formatPolicyCitation,
  refusalHeadline,
  resolveLocale,
  t,
  type PolicyCitation,
} from "./i18n";

export interface RefusalView {
  code: string;
  messageEn?: string;
  messageAr?: string;
  missing?: string[];
  nextSteps?: string[];
}

export interface BilingualNoticeProps {
  locale?: string | null;
  titleEn: string;
  titleAr: string;
  bodyEn?: string;
  bodyAr?: string;
  refusal?: RefusalView;
  citation?: PolicyCitation;
  dateIso?: string;
  maxTitleChars?: number;
}

export function BilingualNotice({
  locale,
  titleEn,
  titleAr,
  bodyEn,
  bodyAr,
  refusal,
  citation,
  dateIso,
  maxTitleChars,
}: BilingualNoticeProps) {
  const loc = resolveLocale(locale);
  const dir = direction(loc);
  const rawTitle = loc === "ar" ? titleAr : titleEn;
  const title = maxTitleChars ? fitText(rawTitle, maxTitleChars, loc) : rawTitle;
  const body = loc === "ar" ? (bodyAr ?? "") : (bodyEn ?? "");
  const refusalText = refusal
    ? (loc === "ar"
        ? (refusal.messageAr ?? refusalHeadline(refusal.code, loc))
        : (refusal.messageEn ?? refusalHeadline(refusal.code, loc)))
    : "";

  return (
    <section
      className="enterprise-bilingual-notice"
      lang={loc}
      dir={dir}
      data-locale={loc}
      data-direction={dir}
    >
      <h3 dir={dir}>{title}</h3>
      {body ? <p dir={dir}>{body}</p> : null}
      {refusal ? (
        <div
          className="enterprise-refusal"
          role="alert"
          data-refusal-code={refusal.code}
          dir={dir}
        >
          <strong>{refusalText}</strong>
          {refusal.missing && refusal.missing.length > 0 ? (
            <p>
              <span>{t("common.missing", loc)}: </span>
              <span>{refusal.missing.join("; ")}</span>
            </p>
          ) : null}
          {refusal.nextSteps && refusal.nextSteps.length > 0 ? (
            <p>
              <span>{t("common.nextSteps", loc)}: </span>
              <span>{refusal.nextSteps.join("; ")}</span>
            </p>
          ) : null}
        </div>
      ) : null}
      {citation ? (
        <p className="enterprise-policy-citation" data-policy-citation="true" dir={dir}>
          {formatPolicyCitation(citation, loc)}
        </p>
      ) : null}
      {dateIso ? (
        <time className="enterprise-date" dateTime={dateIso} dir={dir}>
          {formatDateGST(dateIso, loc)}
        </time>
      ) : null}
    </section>
  );
}
