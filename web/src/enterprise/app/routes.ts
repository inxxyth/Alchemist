import { ENTERPRISE_FEATURE_FLAGS } from "../features";
import { pickText, type LocalizedText } from "./i18n";

export type SurfaceId =
  | "today"
  | "ask-work"
  | "investigate"
  | "work-queue"
  | "library"
  | "graph-memory"
  | "connect-admin";

export type SurfacePath =
  | "/today"
  | "/ask-work"
  | "/investigate"
  | "/work-queue"
  | "/library"
  | "/graph-memory"
  | "/connect-admin";

export interface SurfaceDefinition {
  id: SurfaceId;
  path: SurfacePath;
  label: LocalizedText;
  description: LocalizedText;
  requiredFlag?: string;
}

/**
 * The seven Phase 5 workspace surfaces. Flagged surfaces stay hidden until the
 * backend meta endpoint reports the flag as true. The production shell mounts
 * each connected surface; routes without a mounted view render an honest
 * unavailable state rather than invented content.
 */
export const SURFACES: readonly SurfaceDefinition[] = [
  {
    id: "today",
    path: "/today",
    label: { en: "Today", ar: "اليوم" },
    description: {
      en: "What needs your attention today and what is waiting for approval.",
      ar: "ما يحتاج إلى انتباهك اليوم وما ينتظر الموافقة.",
    },
    requiredFlag: ENTERPRISE_FEATURE_FLAGS.today,
  },
  {
    id: "ask-work",
    path: "/ask-work",
    label: { en: "Ask & Work", ar: "اسأل واعمل" },
    description: {
      en: "Ask a question in plain language or prepare work for review.",
      ar: "اطرح سؤالاً بلغة واضحة أو جهّز عملاً للمراجعة.",
    },
    requiredFlag: ENTERPRISE_FEATURE_FLAGS.askWork,
  },
  {
    id: "investigate",
    path: "/investigate",
    label: { en: "Investigate", ar: "تحقق" },
    description: {
      en: "Open an investigation with the evidence behind each answer.",
      ar: "افتح تحقيقاً مع الأدلة وراء كل إجابة.",
    },
    requiredFlag: ENTERPRISE_FEATURE_FLAGS.investigationCanvas,
  },
  {
    id: "work-queue",
    path: "/work-queue",
    label: { en: "Work queue", ar: "قائمة العمل" },
    description: {
      en: "Follow-up work prepared for a named staff member to review.",
      ar: "أعمال المتابعة المجهزة ليراجعها موظف محدد بالاسم.",
    },
  },
  {
    id: "library",
    path: "/library",
    label: { en: "Skill Library", ar: "مكتبة المهارات" },
    description: {
      en: "Review draft skills before a person makes them active.",
      ar: "راجع المهارات المسودة قبل أن يفعّلها شخص.",
    },
    requiredFlag: ENTERPRISE_FEATURE_FLAGS.skills,
  },
  {
    id: "graph-memory",
    path: "/graph-memory",
    label: { en: "Graph & memory", ar: "الرسم المعرفي والذاكرة" },
    description: {
      en: "Browse school knowledge and remembered context with sources.",
      ar: "تصفح معرفة المدرسة والسياق المحفوظ مع مصادره.",
    },
  },
  {
    id: "connect-admin",
    path: "/connect-admin",
    label: { en: "Connect & admin", ar: "الاتصال والإدارة" },
    description: {
      en: "School connections, roles and workspace settings.",
      ar: "اتصالات المدرسة والأدوار وإعدادات مساحة العمل.",
    },
  },
] as const;

export const ENTERPRISE_SURFACES = SURFACES;

export type RouteUnavailableReason = "flag-disabled" | "not-connected";

export interface UnavailableRoute {
  kind: "unavailable";
  surface: SurfaceDefinition;
  reason: RouteUnavailableReason;
}

export interface NotFoundRoute {
  kind: "not-found";
  path: string;
}

export type RouteResolution = UnavailableRoute | NotFoundRoute;

export function normalizeRoutePath(raw?: string | null): string {
  let value = (raw ?? "").trim();
  if (!value) return "/";
  const hashIdx = value.indexOf("#");
  if (hashIdx >= 0) value = value.slice(0, hashIdx);
  const queryIdx = value.indexOf("?");
  if (queryIdx >= 0) value = value.slice(0, queryIdx);
  // Hash route "#/today" passed directly.
  if (value.startsWith("#/")) value = value.slice(1);
  if (!value.startsWith("/")) value = `/${value}`;
  value = value.replace(/\/{2,}/g, "/");
  if (/^\/(enterprise-app\.html|enterprise-review\.html|index\.html)$/i.test(value)) {
    return "/";
  }
  if (value.length > 1 && value.endsWith("/")) value = value.slice(0, -1);
  return value || "/";
}

export function readRoutePath(
  hash?: string | null,
  pathname?: string | null,
): string {
  const h = (hash ?? "").trim();
  if (h.startsWith("#/")) return normalizeRoutePath(h.slice(1));
  return normalizeRoutePath(pathname ?? "/");
}

export function surfaceById(id: SurfaceId): SurfaceDefinition | undefined {
  return SURFACES.find((surface) => surface.id === id);
}

export function matchSurface(path: string): SurfaceDefinition | undefined {
  const normalized = normalizeRoutePath(path);
  return SURFACES.find((surface) => surface.path === normalized);
}

export function isSurfaceEnabled(
  surface: SurfaceDefinition,
  flags: Record<string, boolean>,
): boolean {
  return !surface.requiredFlag || flags[surface.requiredFlag] === true;
}

/** Hide surfaces whose required flag is absent or false. */
export function visibleSurfaces(
  flags: Record<string, boolean> | null | undefined,
): SurfaceDefinition[] {
  const safeFlags = flags ?? {};
  return SURFACES.filter((surface) => isSurfaceEnabled(surface, safeFlags));
}

export function firstVisibleSurface(
  flags: Record<string, boolean> | null | undefined,
): SurfaceDefinition | undefined {
  return visibleSurfaces(flags)[0];
}

export function surfaceLabel(surface: SurfaceDefinition, locale?: string | null): string {
  return pickText(surface.label, locale);
}

export function surfaceDescription(
  surface: SurfaceDefinition,
  locale?: string | null,
): string {
  return pickText(surface.description, locale);
}

export function resolveRoute(
  path: string,
  flags: Record<string, boolean> | null | undefined,
): RouteResolution {
  const safeFlags = flags ?? {};
  const normalized = normalizeRoutePath(path);
  const surface =
    normalized === "/" ? firstVisibleSurface(safeFlags) : matchSurface(normalized);
  if (!surface) return { kind: "not-found", path: normalized };
  if (!isSurfaceEnabled(surface, safeFlags)) {
    return { kind: "unavailable", surface, reason: "flag-disabled" };
  }
  // The shell reports unwired surfaces as not connected; main.tsx supplies
  // connected views via renderSurface.
  return { kind: "unavailable", surface, reason: "not-connected" };
}
