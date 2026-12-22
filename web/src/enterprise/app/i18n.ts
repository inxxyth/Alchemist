import {
  direction,
  isMachineCodeHeadline,
  isRtl,
  refusalHeadline,
  resolveLocale,
  t,
  type Locale,
} from "../i18n/i18n";
import { plainRole } from "../plain";

export type { Locale };
export { direction, isMachineCodeHeadline, isRtl, refusalHeadline, resolveLocale, t };

export type LocalizedText = { en: string; ar: string };

export function pickText(text: LocalizedText, locale?: string | null): string {
  const loc = resolveLocale(locale);
  return loc === "ar" ? text.ar : text.en;
}

export function localizedDirection(locale?: string | null): "rtl" | "ltr" {
  return direction(locale);
}

const MESSAGES: Record<string, LocalizedText> = {
  skipLink: {
    en: "Skip to main content",
    ar: "تخطَّ إلى المحتوى الرئيسي",
  },
  brandSub: {
    en: "School workspace",
    ar: "مساحة عمل المدرسة",
  },
  navLabel: {
    en: "Workspace sections",
    ar: "أقسام مساحة العمل",
  },
  navTitle: {
    en: "Sections",
    ar: "الأقسام",
  },
  navEmpty: {
    en: "No sections are switched on for your school yet.",
    ar: "لم يتم تفعيل أي أقسام لمدرستك بعد.",
  },
  navFoot: {
    en: "Nothing is sent or changed without a named staff member's approval.",
    ar: "لا يُرسل أو يُغيَّر شيء دون موافقة موظف محدد بالاسم.",
  },
  loadingTitle: {
    en: "Opening your school workspace…",
    ar: "جارٍ فتح مساحة عمل مدرستك…",
  },
  loadingBody: {
    en: "Checking which sections your school has switched on and whether you are signed in.",
    ar: "جارٍ التحقق من الأقسام المفعّلة لمدرستك ومن تسجيل دخولك.",
  },
  errorTitle: {
    en: "I couldn't open the workspace",
    ar: "تعذر فتح مساحة العمل",
  },
  expiredTitle: {
    en: "Your session has expired",
    ar: "انتهت صلاحية جلسة الدخول",
  },
  expiredBody: {
    en: "Please reopen this page from your school workspace, or check your sign-in again.",
    ar: "يرجى إعادة فتح هذه الصفحة من مساحة عمل مدرستك، أو التحقق من تسجيل الدخول مرة أخرى.",
  },
  anonymousTitle: {
    en: "You're not signed in yet",
    ar: "لم تسجل الدخول بعد",
  },
  anonymousBody: {
    en: "This workspace opens from your school's sign-in page. Nothing is shown until your school confirms who you are.",
    ar: "تُفتح مساحة العمل هذه من صفحة تسجيل الدخول في مدرستك. لا يظهر أي شيء حتى تؤكد المدرسة هويتك.",
  },
  anonymousEmbedBody: {
    en: "Ask your school workspace to open this page for you. The sign-in handshake is handled by the school system, not typed here.",
    ar: "اطلب من مساحة عمل مدرستك فتح هذه الصفحة لك. تتم مصافحة تسجيل الدخول عبر نظام المدرسة، ولا تُكتب هنا.",
  },
  checkSignIn: {
    en: "Check sign-in again",
    ar: "التحقق من تسجيل الدخول مرة أخرى",
  },
  retry: {
    en: "Try again",
    ar: "المحاولة مرة أخرى",
  },
  verifySession: {
    en: "Check sign-in",
    ar: "التحقق من تسجيل الدخول",
  },
  signOut: {
    en: "Sign out",
    ar: "تسجيل الخروج",
  },
  languageToggle: {
    en: "العربية",
    ar: "English",
  },
  languageToggleLabel: {
    en: "Switch language to Arabic",
    ar: "التبديل إلى اللغة الإنجليزية",
  },
  greetingAnonymous: {
    en: "Not signed in",
    ar: "لم يتم تسجيل الدخول",
  },
  greetingExpired: {
    en: "Session expired",
    ar: "انتهت الجلسة",
  },
  notFoundTitle: {
    en: "I couldn't find that page",
    ar: "تعذر العثور على هذه الصفحة",
  },
  notFoundBody: {
    en: "That address is not one of the workspace sections. Choose a section from the menu.",
    ar: "هذا العنوان ليس أحد أقسام مساحة العمل. اختر قسماً من القائمة.",
  },
  goToFirstSection: {
    en: "Open the first available section",
    ar: "فتح أول قسم متاح",
  },
  flagDisabledTitle: {
    en: "This section isn't switched on yet",
    ar: "لم يتم تفعيل هذا القسم بعد",
  },
  flagDisabledBody: {
    en: "Your school hasn't enabled this section for this workspace. Nothing is shown here until it is enabled.",
    ar: "لم تفعّل مدرستك هذا القسم في مساحة العمل هذه. لا يظهر أي شيء هنا حتى يتم تفعيله.",
  },
  flagDisabledNext: {
    en: "Ask your school administrator if you need this section, or choose another section from the menu.",
    ar: "اسأل مسؤول مدرستك إذا كنت بحاجة إلى هذا القسم، أو اختر قسماً آخر من القائمة.",
  },
  notConnectedTitle: {
    en: "This section isn't connected yet",
    ar: "لم يتم ربط هذا القسم بعد",
  },
  notConnectedBody: {
    en: "This section is not connected to your school's live records yet, so there is no real content to show. Nothing here is sample or invented data.",
    ar: "لم يتم ربط هذا القسم بسجلات مدرستك المباشرة بعد، لذلك لا يوجد محتوى حقيقي لعرضه. لا شيء هنا بيانات تجريبية أو مُختلقة.",
  },
  notConnectedNext: {
    en: "Check back once your school enables the connection, or use another available section.",
    ar: "تحقق مرة أخرى بعد أن تفعّل مدرستك الاتصال، أو استخدم قسماً آخر متاحاً.",
  },
  unavailableLabel: {
    en: "Section status",
    ar: "حالة القسم",
  },
  nextStepsLabel: {
    en: "What you can try",
    ar: "ما يمكنك تجربته",
  },
  signedOutNotice: {
    en: "You've been signed out of this workspace.",
    ar: "تم تسجيل خروجك من مساحة العمل هذه.",
  },
  signedInNotice: {
    en: "You're signed in.",
    ar: "تم تسجيل دخولك.",
  },
  verifiedNotice: {
    en: "Your session was verified with the school service.",
    ar: "تم التحقق من جلستك لدى نظام المدرسة.",
  },
  errorBoundaryTitle: {
    en: "Something went wrong while showing this page",
    ar: "حدث خطأ أثناء عرض هذه الصفحة",
  },
  errorBoundaryBody: {
    en: "Reload the page to try again. Your session and any approvals are not changed by this error.",
    ar: "أعد تحميل الصفحة للمحاولة مرة أخرى. لا يغيّر هذا الخطأ جلستك أو أي موافقات.",
  },
  reload: {
    en: "Reload",
    ar: "إعادة التحميل",
  },
  busy: {
    en: "Working…",
    ar: "جارٍ العمل…",
  },
  signedInAs: {
    en: "Signed in as",
    ar: "مسجل الدخول باسم",
  },
};

export function appT(key: string, locale?: string | null): string {
  const pair = MESSAGES[key];
  if (!pair) return key;
  return pickText(pair, locale);
}

export function hasMessage(key: string): boolean {
  return key in MESSAGES;
}

const ROLE_LABELS_AR: Record<string, string> = {
  principal: "المدير",
  attendance_officer: "مسؤول الحضور",
  teacher: "المعلم",
  nurse: "ممرضة المدرسة",
  head_of_year: "رئيس المرحلة",
  head_of_academic: "رئيس القسم الأكاديمي",
  counselor: "المرشد الطلابي",
  senco: "مسؤول الدمج والاحتياجات الخاصة",
  finance: "المالية / أمين الصندوق",
  registrar: "كاتب القيد",
  it_admin: "مسؤول تقنية المعلومات",
  staff: "موظف المدرسة",
  admin: "الإدارة",
};

export function roleLabel(role: string | null | undefined, locale?: string | null): string {
  const loc = resolveLocale(locale);
  const normalized = (role ?? "").trim();
  if (!normalized) {
    return loc === "ar" ? "موظف المدرسة" : "Staff member";
  }
  if (loc === "ar") {
    return ROLE_LABELS_AR[normalized] ?? "موظف المدرسة";
  }
  return plainRole(normalized);
}

export function greetingLabel(
  actor: { roles?: string[]; actor_id?: string; actor_type?: string } | null | undefined,
  locale?: string | null,
  phase?: string,
): string {
  const loc = resolveLocale(locale);
  if (phase === "expired") return appT("greetingExpired", loc);
  if (!actor) return appT("greetingAnonymous", loc);
  const role = actor.roles && actor.roles.length > 0 ? actor.roles[0] : "staff";
  const label = roleLabel(role, loc);
  return loc === "ar" ? `مرحباً، ${label}` : `Welcome, ${label}`;
}

export function noticeMessage(code: string | null | undefined, locale?: string | null): string | null {
  if (!code) return null;
  if (code === "signed_out") return appT("signedOutNotice", locale);
  if (code === "signed_in") return appT("signedInNotice", locale);
  if (code === "session_verified") return appT("verifiedNotice", locale);
  return null;
}

export function formatTimezoneLabel(timezone?: string | null): string {
  return timezone && timezone.trim() ? timezone.trim() : "Asia/Dubai";
}
