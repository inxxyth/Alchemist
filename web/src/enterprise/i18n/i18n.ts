export type Locale = "en" | "ar";

export const SUPPORTED_LOCALES: readonly Locale[] = ["en", "ar"];
export const DEFAULT_LOCALE: Locale = "en";

export function resolveLocale(locale?: string | null): Locale {
  if (!locale) return DEFAULT_LOCALE;
  const normalized = String(locale).trim().toLowerCase().replace("_", "-");
  if (["ar", "ar-ae", "ar-sa", "ar-eg"].includes(normalized)) return "ar";
  return "en";
}

export function direction(locale?: string | null): "rtl" | "ltr" {
  return resolveLocale(locale) === "ar" ? "rtl" : "ltr";
}

export function isRtl(locale?: string | null): boolean {
  return direction(locale) === "rtl";
}

const MESSAGES: Record<Locale, Record<string, string>> = {
  en: {
    "common.approve": "Approve",
    "common.reject": "Reject",
    "common.requestChanges": "Request changes",
    "common.whySeeing": "Why am I seeing this?",
    "common.sources": "Sources",
    "common.today": "Today",
    "common.policyCitation": "Policy citation",
    "common.empty": "Nothing needs your attention right now.",
    "common.missing": "What's missing",
    "common.nextSteps": "What you can try",
  },
  ar: {
    "common.approve": "موافقة",
    "common.reject": "رفض",
    "common.requestChanges": "طلب تعديلات",
    "common.whySeeing": "لماذا أرى هذا؟",
    "common.sources": "المصادر",
    "common.today": "اليوم",
    "common.policyCitation": "الاستشهاد بالسياسة",
    "common.empty": "لا يوجد ما يحتاج إلى انتباهك الآن.",
    "common.missing": "المطلوب",
    "common.nextSteps": "ما يمكنك تجربته",
  },
};

export function t(key: string, locale?: string | null): string {
  const loc = resolveLocale(locale);
  return MESSAGES[loc][key] ?? MESSAGES[DEFAULT_LOCALE][key] ?? key;
}

const REFUSAL_HEADLINES: Record<string, { en: string; ar: string }> = {
  NO_EVIDENCE: {
    en: "I can't answer that yet because the evidence needed is not available.",
    ar: "لا أستطيع الإجابة على هذا السؤال بعد لأن الأدلة اللازمة غير متوفرة.",
  },
  STALE_DATA: {
    en: "I can't give you a reliable answer because the source data is out of date.",
    ar: "لا أستطيع إعطاءك إجابة موثوقة لأن بيانات المصدر قديمة وغير محدثة.",
  },
  INSUFFICIENT_DATA: {
    en: "I can't complete this analysis because there is not enough data in scope.",
    ar: "لا أستطيع إكمال هذا التحليل لعدم وجود بيانات كافية في النطاق المحدد.",
  },
  POLICY_MCP_UNAVAILABLE: {
    en: "I can't confirm the current policy because the live policy service is unavailable.",
    ar: "لا أستطيع تأكيد السياسة الحالية لأن خدمة السياسات المباشرة غير متاحة.",
  },
  POLICY_NOT_FOUND: {
    en: "I can't cite a policy for that because no matching policy or clause was found.",
    ar: "لا أستطيع الاستشهاد بسياسة لذلك لأنه لم يتم العثور على بند مطابق.",
  },
  ACL_DENIED: {
    en: "I can't show that information because your role or scope does not include it.",
    ar: "لا أستطيع عرض هذه المعلومات لأن دورك أو نطاق صلاحياتك لا يشملها.",
  },
  TENANT_DENIED: {
    en: "I can't access that record because it belongs to a different school or group.",
    ar: "لا أستطيع الوصول إلى هذا السجل لأنه يخص مدرسة أو مجموعة أخرى.",
  },
  UNDEFINED_METRIC: {
    en: "I can't calculate that metric because it is not defined in the registry.",
    ar: "لا أستطيع حساب هذا المؤشر لأنه غير معرّف في سجل المؤشرات.",
  },
  GATE_BLOCKED: {
    en: "I can't carry out that action because a named human has not approved it.",
    ar: "لا أستطيع تنفيذ هذا الإجراء لأنه لم يحصل على موافقة إنسان محدد.",
  },
  OFFLINE_MODE_LIMIT: {
    en: "External language models are disabled in fallback mode right now.",
    ar: "النماذج اللغوية الخارجية معطلة في وضع الاحتياط الآن.",
  },
  CONSENT_REQUIRED: {
    en: "I can't send that message because there is no active consent for that channel.",
    ar: "لا أستطيع إرسال تلك الرسالة لعدم وجود موافقة سارية للقناة المختارة.",
  },
  CURFEW_BLOCKED: {
    en: "I can't send that message during quiet hours without an urgent bypass.",
    ar: "لا أستطيع إرسال تلك الرسالة ضمن ساعات الهدوء دون استثناء طارئ.",
  },
  DISCLOSURE_BLOCKED: {
    en: "I can't send that content because the independent disclosure check blocked it.",
    ar: "لا أستطيع إرسال هذا المحتوى لأن فحص الإفصاح المستقل منعه.",
  },
  UNVERIFIED_RECIPIENT: {
    en: "I can't send that message because the recipient is not school-verified.",
    ar: "لا أستطيع إرسال تلك الرسالة لأن المستلم غير موثق من المدرسة.",
  },
  TEMPLATE_NOT_APPROVED: {
    en: "I can't send that message because the template is not school-approved.",
    ar: "لا أستطيع إرسال تلك الرسالة لأن القالب غير معتمد من المدرسة.",
  },
  CHANNEL_NOT_VERIFIED: {
    en: "I can't send through that channel because it is not a school-verified channel.",
    ar: "لا أستطيع الإرسال عبر تلك القناة لأنها غير موثقة من المدرسة.",
  },
  FAMILY_ANTI_FATIGUE: {
    en: "I can't send another message to this family for the same issue today.",
    ar: "لا أستطيع إرسال رسالة أخرى لهذه الأسرة بشأن القضية نفسها اليوم.",
  },
  ACTION_MISMATCH: {
    en: "I can't stage that action because it does not match the request or rule.",
    ar: "لا أستطيع تجهيز هذا الإجراء لأنه لا يطابق الطلب الأصلي.",
  },
  UNTRUSTED_INSTRUCTION: {
    en: "I can't act on instructions found inside untrusted content.",
    ar: "لا أستطيع تنفيذ تعليمات وجدت داخل محتوى غير موثوق.",
  },
  SKILL_INVALID: {
    en: "I can't activate that skill because it has not passed validation and evals.",
    ar: "لا أستطيع تفعيل تلك المهارة لأنها لم تجتز التحقق والتقييم.",
  },
  PLANNER_UNAVAILABLE: {
    en: "I can't plan a new investigation with AI right now because planning is unavailable.",
    ar: "لا أستطيع التخطيط لتحقيق جديد بالذكاء الاصطناعي الآن لأن التخطيط غير متاح.",
  },
};

const BARE_CODE_RE = /^[A-Z][A-Z0-9_]{2,}$/;

export function isMachineCodeHeadline(text: string): boolean {
  return BARE_CODE_RE.test(text.trim());
}

export function refusalHeadline(code: string, locale?: string | null): string {
  const loc = resolveLocale(locale);
  const entry = REFUSAL_HEADLINES[code];
  if (entry) return entry[loc];
  return loc === "ar"
    ? "لا أستطيع إكمال هذا الطلب الآن، ويرجى مراجعة التفاصيل والمحاولة مرة أخرى."
    : "I can't complete that request right now; please review the details and try again.";
}

export interface PolicyCitation {
  source: string;
  revision: string;
  effective_date: string;
  document_id?: string;
  clause_id?: string;
  snapshot_id?: string;
}

export function formatPolicyCitation(
  citation: PolicyCitation,
  locale?: string | null,
): string {
  const loc = resolveLocale(locale);
  const labels =
    loc === "ar"
      ? { source: "المصدر", revision: "المراجعة", effective: "تاريخ السريان", clause: "البند", document: "الوثيقة", snapshot: "النسخة", sep: " • " }
      : { source: "Source", revision: "Revision", effective: "Effective", clause: "Clause", document: "Document", snapshot: "Snapshot", sep: " • " };
  const parts = [
    `${labels.source}: ${citation.source}`,
    `${labels.revision}: ${citation.revision}`,
    `${labels.effective}: ${citation.effective_date}`,
  ];
  if (citation.clause_id) parts.push(`${labels.clause}: ${citation.clause_id}`);
  if (citation.document_id) parts.push(`${labels.document}: ${citation.document_id}`);
  if (citation.snapshot_id) parts.push(`${labels.snapshot}: ${citation.snapshot_id}`);
  return parts.join(labels.sep);
}

const EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"];

export function formatDateGST(iso: string, locale?: string | null): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    throw new Error(`invalid ISO datetime: ${iso}`);
  }
  const loc = resolveLocale(locale);
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Dubai",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(date);
  const get = (type: string): string => parts.find((p) => p.type === type)?.value ?? "";
  const day = Number(get("day"));
  const monthIndex = Number(get("month")) - 1;
  const year = get("year");
  const hour = get("hour") === "24" ? "00" : get("hour");
  const minute = get("minute");
  if (loc === "ar") {
    return `${day} ${AR_MONTHS[monthIndex] ?? ""} ${year}، ${hour}:${minute} بتوقيت الخليج (UTC+04:00)`;
  }
  return `${day} ${EN_MONTHS[monthIndex] ?? ""} ${year}, ${hour}:${minute} GST (UTC+04:00)`;
}

export function fitText(text: string, maxChars: number, locale?: string | null): string {
  if (maxChars < 1) throw new Error("maxChars must be >= 1");
  if (text.length <= maxChars) return text;
  if (maxChars === 1) return "…";
  if (isRtl(locale)) {
    return "…" + [...text].slice(-(maxChars - 1)).join("");
  }
  return [...text].slice(0, maxChars - 1).join("") + "…";
}

const PARENT_TEMPLATES: Record<string, Record<Locale, { subject: string; body: string }>> = {
  attendance_notice: {
    en: {
      subject: "Attendance notice for {school_name}",
      body: "{family_label}, our records show an attendance matter that needs your attention. {details}",
    },
    ar: {
      subject: "إشعار حضور من {school_name}",
      body: "{family_label}، تشير سجلاتنا إلى وجود مسألة حضور تحتاج إلى اهتمامكم. {details}",
    },
  },
};

export function renderParentTemplate(
  templateId: string,
  locale: string | null | undefined,
  values: Record<string, string>,
): { locale: Locale; direction: "rtl" | "ltr"; subject: string; body: string } {
  const template = PARENT_TEMPLATES[templateId];
  if (!template) throw new Error(`unknown parent template: ${templateId}`);
  const loc = resolveLocale(locale);
  const item = template[loc];
  const fill = (text: string): string =>
    text.replace(/\{([a-z_]+)\}/g, (_match, key: string) => {
      if (!(key in values)) throw new Error(`missing template value: ${key}`);
      return values[key];
    });
  return {
    locale: loc,
    direction: direction(loc),
    subject: fill(item.subject),
    body: fill(item.body),
  };
}
