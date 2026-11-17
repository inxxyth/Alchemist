export type Locale = "en" | "ar";

// Defaults mirror the `branding:` block in client.manifest.yml; the VITE_*
// values are build-time overrides for white-labelled deployments.
const env = import.meta.env;

export const branding: {
  productName: string;
  shortName: string;
  productTagline: string;
  logoUrl: string;
  brandColor: string;
  locales: Locale[];
  defaultLocale: Locale;
} = {
  productName: env.VITE_PRODUCT_NAME ?? "MSOE Alchemist",
  shortName: env.VITE_PRODUCT_SHORT_NAME ?? "Alchemist",
  productTagline: env.VITE_PRODUCT_TAGLINE ?? "School operations",
  logoUrl: env.VITE_LOGO_URL ?? "",
  brandColor: env.VITE_BRAND_PRIMARY ?? "",
  locales: ["en", "ar"] as Locale[],
  defaultLocale: ((env.VITE_LOCALE ?? "en") as Locale) === "ar" ? "ar" : "en",
};

const messages = {
  en: {
    plugin: "Alan",
    chat: "Chat",
    artifacts: "Artifacts",
    dashboard: "Dashboard",
    agent: "Agent",
    attendance: "Attendance",
    clinic: "Clinic",
    compliance: "Compliance",
    grading: "Grading desk",
    curriculum: "Curriculum",
    substitutes: "Substitutes",
    executive: "Executive",
    sinker: "Portal sinker",
    approvals: "Approvals",
    audit: "Audit",
    graph: "Graph",
    templates: "Templates",
    approvalNote: "Human approval required for every write",
    signedInAs: "Signed in as",
    signOut: "Sign out",
    language: "العربية",
    accessDenied: "Not available for your role",
    accessDeniedDetail: "Ask a school administrator to grant the required permission.",
    signInTitle: "Connect to Alchemist",
    signInDetail:
      "Open this dashboard from your school system for single sign-on, or enter a service key for local development.",
    serviceKey: "Service API key",
    serviceKeyHint: "Held in memory only — never written to browser storage.",
    signIn: "Sign in",
    signInFailed: "Sign-in failed",
  },
  ar: {
    plugin: "آلان",
    chat: "المحادثة",
    artifacts: "الملفات",
    dashboard: "لوحة المعلومات",
    agent: "العميل الذكي",
    attendance: "الحضور",
    clinic: "العيادة",
    compliance: "الامتثال",
    grading: "مكتب التصحيح",
    curriculum: "المناهج",
    substitutes: "البدلاء",
    executive: "الإدارة التنفيذية",
    sinker: "مستلم البوابة",
    approvals: "الموافقات",
    audit: "التدقيق",
    graph: "الرسم المعرفي",
    templates: "القوالب",
    approvalNote: "يلزم اعتماد بشري لكل عملية كتابة",
    signedInAs: "مسجّل الدخول باسم",
    signOut: "تسجيل الخروج",
    language: "English",
    accessDenied: "غير متاح لدورك",
    accessDeniedDetail: "اطلب من مسؤول النظام المدرسي منحك الصلاحية المطلوبة.",
    signInTitle: "الاتصال بـ Alchemist",
    signInDetail:
      "افتح لوحة المعلومات من نظام مدرستك للدخول الموحّد، أو أدخل مفتاح خدمة للتطوير المحلي.",
    serviceKey: "مفتاح خدمة API",
    serviceKeyHint: "يبقى في الذاكرة فقط — لا يُكتب في تخزين المتصفح.",
    signIn: "تسجيل الدخول",
    signInFailed: "فشل تسجيل الدخول",
  },
} as const;

export type MessageKey = keyof (typeof messages)["en"];

export function translate(locale: Locale, key: MessageKey): string {
  return messages[locale][key] ?? messages.en[key];
}

export const navPermission: Record<string, string | null> = {
  "/plugin": "chat",
  "/chat": "chat",
  "/artifacts": "chat",
  "/": "dashboard",
  "/agent": "executive",
  "/attendance": "approvals",
  "/clinic": "clinic",
  "/compliance": "compliance",
  "/grading": "curriculum",
  "/curriculum": "curriculum",
  "/substitutes": "substitutes",
  "/executive": "executive",
  "/sinker": "approvals",
  "/approvals": "approvals",
  "/audit": "audit",
  "/graph": "graph",
  "/templates": "templates.manage",
};
