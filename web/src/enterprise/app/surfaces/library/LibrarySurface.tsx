import { useEffect, useMemo, useState, type FormEvent, type ReactElement, type ReactNode } from "react";

import { plainErrorMessage, type FetchLike } from "../../api";
import { direction, type Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import "./library.css";

export const DEFAULT_LIBRARY_BASE_URL = "/api/enterprise/v1";

export interface SkillRecord {
  skill_id: string;
  name?: string;
  description?: string;
  version?: string;
  status?: string;
  category?: string;
  activated?: boolean;
  protected_core?: boolean;
  two_key_promotion?: boolean;
  checks?: string[];
  queries?: string[];
  templates?: string[];
  references?: string[];
  eval_cases?: Array<Record<string, unknown>>;
  skill_md?: string;
  validation?: Record<string, unknown>;
  versions?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface MarketplacePack {
  pack_id: string;
  version?: string;
  title?: string;
  scope?: string;
  publisher_actor_id?: string;
  skills?: Array<Record<string, unknown>>;
  digest?: string;
  key_id?: string;
  [key: string]: unknown;
}

export interface CuratorReport {
  generated_at?: string;
  skills?: Record<string, SkillRecord>;
  duplicates?: Array<{ category?: string; name?: string; skill_ids?: string[] }>;
  stale_candidates?: string[];
  [key: string]: unknown;
}

export interface LibrarySurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
}

export type LibraryTab = "library" | "curator" | "marketplace";
export const LIBRARY_TABS: readonly LibraryTab[] = ["library", "curator", "marketplace"];

interface Copy {
  eyebrow: string;
  title: string;
  tabs: Record<LibraryTab, string>;
  loading: string;
  refresh: string;
  empty: string;
  count: string;
  status: string;
  category: string;
  unknown: string;
  open: string;
  close: string;
  protectedCore: string;
  twoKey: string;
  checks: string;
  evals: string;
  procedure: string;
  references: string;
  queries: string;
  templates: string;
  versions: string;
  draftTitle: string;
  name: string;
  description: string;
  draftAction: string;
  working: string;
  promote: string;
  rollback: string;
  note: string;
  twoKeyNotice: string;
  curatorTitle: string;
  stale: string;
  duplicates: string;
  marketplaceTitle: string;
  marketplaceUnavailable: string;
  packs: string;
  importTitle: string;
  importBody: string;
  importAction: string;
  certify: string;
  install: string;
  imported: string;
  refusalTitle: string;
  errorTitle: string;
  skillStatus: Record<string, string>;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    eyebrow: "Library & skills",
    title: "Skills, templates and marketplace",
    tabs: { library: "Library", curator: "Curator", marketplace: "Marketplace" },
    loading: "Loading skills and templates…",
    refresh: "Refresh",
    empty: "No skills are available to your role yet.",
    count: "skills",
    status: "Status",
    category: "Category",
    unknown: "Unknown",
    open: "Open skill",
    close: "Close",
    protectedCore: "Protected core — locked",
    twoKey: "Two-key promotion required",
    checks: "Checks",
    evals: "Quality checks",
    procedure: "Procedure",
    references: "Policy references",
    queries: "Queries",
    templates: "Templates",
    versions: "Versions",
    draftTitle: "Create a skill draft",
    name: "Skill name",
    description: "Plain-English description",
    draftAction: "Save draft",
    working: "Working…",
    promote: "Request promotion",
    rollback: "Roll back to previous version",
    note: "Review note",
    twoKeyNotice:
      "Promotion is never self-activation: a second named approver must sign in separately when two-key review is required.",
    curatorTitle: "Curator review",
    stale: "Stale candidates",
    duplicates: "Duplicate groups",
    marketplaceTitle: "Marketplace packs",
    marketplaceUnavailable:
      "The marketplace cannot verify pack signatures in this deployment yet, so packs cannot be imported.",
    packs: "Available packs",
    importTitle: "Import a signed pack",
    importBody:
      "Paste a signed pack payload to quarantine, scan and optionally certify or install it as a draft. Nothing becomes active automatically.",
    importAction: "Import pack",
    certify: "Certify after scan",
    install: "Install as draft",
    imported: "Pack imported. Review the scan result before use.",
    refusalTitle: "That action is blocked for now",
    errorTitle: "That could not be completed",
    skillStatus: {
      draft: "Draft",
      review: "In review",
      approved: "Approved",
      active: "Active",
      deprecated: "Deprecated",
      archived: "Archived",
      retired: "Retired",
    },
  },
  ar: {
    eyebrow: "المكتبة والمهارات",
    title: "المهارات والقوالب والسوق",
    tabs: { library: "المكتبة", curator: "أمين المحتوى", marketplace: "السوق" },
    loading: "جارٍ تحميل المهارات والقوالب…",
    refresh: "تحديث",
    empty: "لا توجد مهارات متاحة لدورك بعد.",
    count: "مهارة",
    status: "الحالة",
    category: "الفئة",
    unknown: "غير معروف",
    open: "فتح المهارة",
    close: "إغلاق",
    protectedCore: "النواة المحمية — مقفلة",
    twoKey: "يتطلب ترقية بمفتاحين",
    checks: "الفحوص",
    evals: "التقييمات",
    procedure: "الإجراء",
    references: "مراجع السياسة",
    queries: "الاستعلامات",
    templates: "القوالب",
    versions: "الإصدارات",
    draftTitle: "إنشاء مسودة مهارة",
    name: "اسم المهارة",
    description: "وصف بالإنجليزية المبسطة",
    draftAction: "حفظ المسودة",
    working: "جارٍ العمل…",
    promote: "طلب الترقية",
    rollback: "العودة إلى الإصدار السابق",
    note: "ملاحظة المراجعة",
    twoKeyNotice:
      "الترقية ليست تفعيلاً ذاتياً: يجب أن يسجل مسؤول ثانٍ معتمد الدخول بشكل منفصل عند الحاجة إلى مراجعة بمفتاحين.",
    curatorTitle: "مراجعة أمين المحتوى",
    stale: "مرشحات قديمة",
    duplicates: "مجموعات مكررة",
    marketplaceTitle: "حزم السوق",
    marketplaceUnavailable:
      "لا يستطيع السوق التحقق من توقيعات الحزم في هذا النشر بعد، لذلك لا يمكن استيراد الحزم.",
    packs: "الحزم المتاحة",
    importTitle: "استيراد حزمة موقعة",
    importBody:
      "الصق حزمة موقعة للحجر والفحص، ويمكنك اعتمادها أو تثبيتها كمسودة. لا يصبح أي شيء نشطاً تلقائياً.",
    importAction: "استيراد الحزمة",
    certify: "اعتماد بعد الفحص",
    install: "تثبيت كمسودة",
    imported: "تم استيراد الحزمة. راجع نتيجة الفحص قبل الاستخدام.",
    refusalTitle: "هذا الإجراء محجوب حالياً",
    errorTitle: "تعذر إكمال ذلك",
    skillStatus: {
      draft: "مسودة",
      review: "قيد المراجعة",
      approved: "معتمدة",
      active: "نشطة",
      deprecated: "متقادمة",
      archived: "مؤرشفة",
      retired: "مسحوبة",
    },
  },
};

function copy(locale: Locale): Copy {
  return COPY[locale === "ar" ? "ar" : "en"];
}

export function skillStatusLabel(status: string | undefined, locale: Locale): string {
  const c = copy(locale);
  const key = (status ?? "").toLowerCase();
  return c.skillStatus[key] ?? (key ? status ?? c.unknown : c.unknown);
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function defaultReadCookie(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) return null;
  for (const part of document.cookie.split(";")) {
    const idx = part.indexOf("=");
    if (idx < 0) continue;
    if (part.slice(0, idx).trim() !== name) continue;
    const raw = part.slice(idx + 1).trim();
    try {
      return decodeURIComponent(raw);
    } catch {
      return raw;
    }
  }
  return null;
}

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") return Promise.reject(new Error("fetch is unavailable"));
  return fetch(input, init);
}

export class LibraryApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly refusal: boolean;
  readonly detail: string | null;

  constructor(code: string, status: number, refusal: boolean, detail: string | null = null) {
    super(code);
    this.name = "LibraryApiError";
    this.code = code;
    this.status = status;
    this.refusal = refusal;
    this.detail = detail;
  }
}

export function libraryErrorText(error: unknown, locale: Locale): string {
  const c = copy(locale);
  const code = error instanceof LibraryApiError ? error.code : "UNKNOWN_ERROR";
  const known: Record<string, { en: string; ar: string }> = {
    FEATURE_DISABLED: {
      en: "Skills and the marketplace are not enabled for this school yet. Ask an administrator to turn them on.",
      ar: "المهارات والسوق غير مفعّلة لهذه المدرسة بعد. اطلب من المسؤول تفعيلها.",
    },
    FORBIDDEN: {
      en: "Your role does not allow this skill or marketplace action.",
      ar: "دورك لا يسمح بهذا الإجراء على المهارات أو السوق.",
    },
    ACL_DENIED: {
      en: "Your role does not allow this skill or marketplace action.",
      ar: "دورك لا يسمح بهذا الإجراء على المهارات أو السوق.",
    },
    TENANT_DENIED: {
      en: "That item belongs to a different school or group than your session.",
      ar: "هذا العنصر يخص مدرسة أو مجموعة مختلفة عن جلستك.",
    },
    NOT_FOUND: {
      en: "That skill was not found in this school.",
      ar: "لم يتم العثور على هذه المهارة في هذه المدرسة.",
    },
    TWO_KEY_REQUIRED: {
      en: "This promotion needs a second named approver in a separate session. Nothing was activated.",
      ar: "تحتاج هذه الترقية إلى مسؤول ثانٍ معتمد في جلسة منفصلة. لم يتم تفعيل شيء.",
    },
    GATE_BLOCKED: {
      en: "This change must go through the approval gate with named human reviewers. Nothing was activated.",
      ar: "يجب أن يمر هذا التغيير عبر بوابة الموافقة بمراجعين بشريين معتمدين. لم يتم تفعيل أي شيء.",
    },
    MARKETPLACE_VERIFICATION_UNAVAILABLE: {
      en: "The marketplace cannot verify pack signatures in this deployment yet, so the pack was not imported.",
      ar: "لا يستطيع السوق التحقق من توقيعات الحزم في هذا النشر بعد، لذلك لم تُستورد الحزمة.",
    },
    INVALID_REQUEST: {
      en: "The request is incomplete or not valid. Check the form and try again.",
      ar: "الطلب غير مكتمل أو غير صالح. تحقق من النموذج وحاول مرة أخرى.",
    },
    AUTH_REQUIRED: {
      en: "Sign in to continue.",
      ar: "يرجى تسجيل الدخول للمتابعة.",
    },
  };
  const entry = known[code];
  if (entry) return locale === "ar" ? entry.ar : entry.en;
  const message = error instanceof Error && error.message && !/^[A-Z0-9_]+$/.test(error.message)
    ? error.message
    : null;
  if (message) return message;
  return plainErrorMessage(code, locale, null) || (locale === "ar" ? c.errorTitle : c.errorTitle);
}

function errorFromResponse(payload: unknown, status: number): LibraryApiError {
  const root = asRecord(payload);
  const detail = asRecord(root?.detail);
  const source = detail ?? root ?? {};
  const rawCode = source.code ?? root?.code;
  const code =
    typeof rawCode === "string" && rawCode.trim()
      ? rawCode.trim().toUpperCase()
      : status === 401
        ? "AUTH_REQUIRED"
        : status === 403
          ? "FORBIDDEN"
          : status === 404
            ? "NOT_FOUND"
            : "UNKNOWN_ERROR";
  const rawMessage = source.message ?? root?.message;
  const message = typeof rawMessage === "string" && rawMessage.trim() ? rawMessage.trim() : null;
  const refusal = status === 422 || status === 409 || /REFUS|GATE|TWO_KEY|ACL_|TENANT_|FORBIDDEN/.test(code);
  return new LibraryApiError(code, status, refusal, message);
}

function normalizeSkillRecord(raw: unknown): SkillRecord {
  const record = asRecord(raw);
  if (!record) throw new LibraryApiError("INVALID_RESPONSE", 200, false);
  const pkg = asRecord(record.package);
  const merged: SkillRecord = pkg
    ? {
        ...(pkg as SkillRecord),
        ...(record as SkillRecord),
        ...(record.skill_id ? {} : { skill_id: String(pkg.skill_id ?? "") }),
      }
    : (record as SkillRecord);
  if (!merged.skill_id) throw new LibraryApiError("INVALID_RESPONSE", 200, false);
  return merged;
}

export interface LibraryApi {
  listSkills(): Promise<SkillRecord[]>;
  getSkill(skillId: string): Promise<SkillRecord>;
  curator(): Promise<CuratorReport>;
  draftSkill(input: { name: string; description: string; category: string }): Promise<SkillRecord>;
  promoteSkill(skillId: string, note: string): Promise<unknown>;
  rollbackSkill(skillId: string, note: string): Promise<unknown>;
  listPacks(): Promise<MarketplacePack[]>;
  importPack(pack: unknown, certify: boolean, install: boolean): Promise<unknown>;
}

export function createLibraryApi(options: {
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
} = {}): LibraryApi {
  const base = (options.baseUrl ?? DEFAULT_LIBRARY_BASE_URL).replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const readCsrf = options.readCsrf ?? (() => defaultReadCookie("alan_csrf"));

  async function requestJson<T>(path: string, method: "GET" | "POST", body?: unknown): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    const init: RequestInit = { method, headers, credentials: "include" };
    if (method !== "GET") {
      headers["Content-Type"] = "application/json";
      const token = readCsrf();
      if (token) headers["X-CSRF-Token"] = token;
      init.body = JSON.stringify(body ?? {});
    }
    let response: Response;
    try {
      response = await fetchImpl(`${base}${path}`, init);
    } catch {
      throw new LibraryApiError("NETWORK_ERROR", 0, false);
    }
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) throw errorFromResponse(payload, response.status);
    if (payload === null) throw new LibraryApiError("INVALID_RESPONSE", response.status, false);
    return payload as T;
  }

  return {
    async listSkills() {
      const payload = asRecord(await requestJson<unknown>("/skills", "GET"));
      const raw = payload?.skills;
      if (!Array.isArray(raw)) throw new LibraryApiError("INVALID_RESPONSE", 200, false);
      return raw.filter((item) => asRecord(item) !== null).map(normalizeSkillRecord);
    },
    async getSkill(skillId) {
      const payload = await requestJson<unknown>(`/skills/${encodeURIComponent(skillId)}`, "GET");
      return normalizeSkillRecord(payload);
    },
    async curator() {
      const payload = asRecord(await requestJson<unknown>("/skills/curator", "GET"));
      if (!payload) throw new LibraryApiError("INVALID_RESPONSE", 200, false);
      return payload as CuratorReport;
    },
    async draftSkill(input) {
      const payload = asRecord(
        await requestJson<unknown>("/skills/draft", "POST", {
          name: input.name,
          description: input.description,
          category: input.category || "general",
          scope_level: "school",
          triggers: ["manual"],
          requested_permissions: [],
        }),
      );
      if (!payload) throw new LibraryApiError("INVALID_RESPONSE", 200, false);
      return normalizeSkillRecord(payload);
    },
    async promoteSkill(skillId, note) {
      return requestJson<unknown>(`/skills/${encodeURIComponent(skillId)}/promote`, "POST", {
        target_status: "active",
        note,
      });
    },
    async rollbackSkill(skillId, note) {
      return requestJson<unknown>(`/skills/${encodeURIComponent(skillId)}/rollback`, "POST", {
        note,
      });
    },
    async listPacks() {
      const payload = asRecord(await requestJson<unknown>("/marketplace/packs", "GET"));
      const raw = payload?.packs;
      if (!Array.isArray(raw)) throw new LibraryApiError("INVALID_RESPONSE", 200, false);
      return raw.filter((item): item is MarketplacePack => asRecord(item) !== null);
    },
    async importPack(pack, certify, install) {
      return requestJson<unknown>("/marketplace/packs/import", "POST", {
        pack,
        certify,
        install,
      });
    },
  };
}

export interface LibraryViewState {
  tab: LibraryTab;
  loading: boolean;
  busy: boolean;
  error: unknown;
  packsError: unknown;
  skills: SkillRecord[];
  curator: CuratorReport | null;
  selected: SkillRecord | null;
  packs: MarketplacePack[];
  notice: string | null;
}

function Badge({ children, tone }: { children: ReactNode; tone?: "warn" | "ok" }): ReactElement {
  return <span className={`alan-library-chip${tone ? ` alan-library-chip-${tone}` : ""}`}>{children}</span>;
}

function ListBlock({ title, items }: { title: string; items: unknown }): ReactElement | null {
  if (!Array.isArray(items) || items.length === 0) return null;
  return (
    <div className="alan-library-block">
      <h4>{title}</h4>
      <ul>
        {items.map((item, index) => (
          <li key={index}>{typeof item === "string" ? item : JSON.stringify(item)}</li>
        ))}
      </ul>
    </div>
  );
}

export function SkillDetailPanel({
  skill,
  locale,
  busy,
  onClose,
  onPromote,
  onRollback,
}: {
  skill: SkillRecord;
  locale: Locale;
  busy: boolean;
  onClose: () => void;
  onPromote: (skillId: string, note: string) => void;
  onRollback: (skillId: string, note: string) => void;
}): ReactElement {
  const c = copy(locale);
  const [note, setNote] = useState("");
  const versions = Array.isArray(skill.versions) ? skill.versions : [];
  const twoKey = skill.two_key_promotion === true || skill.protected_core === true;
  return (
    <section
      className="alan-library-detail"
      aria-label={skill.name ?? skill.skill_id}
      data-skill-id={skill.skill_id}
    >
      <header className="alan-library-detail-head">
        <div>
          <h2>{skill.name ?? skill.skill_id}</h2>
          <p>{skill.description ?? c.unknown}</p>
          <p className="alan-library-chips">
            <Badge>{skillStatusLabel(skill.status, locale)}</Badge>
            <Badge>{skill.category ?? c.unknown}</Badge>
            {skill.version ? <Badge>v{skill.version}</Badge> : null}
            {skill.activated ? <Badge tone="ok">{skillStatusLabel("active", locale)}</Badge> : null}
            {skill.protected_core ? <Badge tone="warn">{c.protectedCore}</Badge> : null}
            {skill.two_key_promotion ? <Badge tone="warn">{c.twoKey}</Badge> : null}
          </p>
        </div>
        <button type="button" className="alan-library-button alan-library-button-quiet" onClick={onClose}>
          {c.close}
        </button>
      </header>
      {twoKey ? (
        <p className="alan-library-note" role="note">
          {c.twoKeyNotice}
        </p>
      ) : null}
      <ListBlock title={c.checks} items={skill.checks} />
      <ListBlock title={c.evals} items={skill.eval_cases} />
      <ListBlock title={c.queries} items={skill.queries} />
      <ListBlock title={c.templates} items={skill.templates} />
      <ListBlock title={c.references} items={skill.references} />
      {skill.skill_md ? (
        <div className="alan-library-block">
          <h4>{c.procedure}</h4>
          <pre className="alan-library-pre">{skill.skill_md}</pre>
        </div>
      ) : null}
      {versions.length > 0 ? (
        <div className="alan-library-block">
          <h4>{c.versions}</h4>
          <ul>
            {versions.map((version, index) => (
              <li key={index}>
                {String(version.version ?? "")} — {skillStatusLabel(String(version.status ?? ""), locale)}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="alan-library-actions">
        <label className="alan-library-field">
          <span>{c.note}</span>
          <input value={note} onChange={(event) => setNote(event.target.value)} maxLength={500} />
        </label>
        <button
          type="button"
          className="alan-library-button"
          disabled={busy || skill.status === "active" || skill.protected_core === true}
          onClick={() => onPromote(skill.skill_id, note)}
        >
          {c.promote}
        </button>
        <button
          type="button"
          className="alan-library-button alan-library-button-quiet"
          disabled={busy || versions.length < 2}
          onClick={() => onRollback(skill.skill_id, note)}
        >
          {c.rollback}
        </button>
      </div>
    </section>
  );
}

export function LibraryView({
  state,
  locale,
  onTab,
  onRefresh,
  onOpen,
  onDraft,
  onPromote,
  onRollback,
  onImportPack,
  onCloseSkill,
}: {
  state: LibraryViewState;
  locale: Locale;
  onTab: (tab: LibraryTab) => void;
  onRefresh: () => void;
  onOpen: (skillId: string) => void;
  onDraft: (input: { name: string; description: string; category: string }) => void;
  onPromote: (skillId: string, note: string) => void;
  onRollback: (skillId: string, note: string) => void;
  onImportPack: (raw: string, certify: boolean, install: boolean) => void;
  onCloseSkill: () => void;
}): ReactElement {
  const c = copy(locale);
  const [draftName, setDraftName] = useState("");
  const [draftDescription, setDraftDescription] = useState("");
  const [draftCategory, setDraftCategory] = useState("general");
  const [packText, setPackText] = useState("");
  const [certify, setCertify] = useState(false);
  const [install, setInstall] = useState(false);
  const curatorSkills = useMemo(() => {
    const raw = state.curator?.skills;
    if (!raw || typeof raw !== "object") return [];
    return Object.values(raw);
  }, [state.curator]);

  function handleDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draftName.trim()) return;
    onDraft({
      name: draftName.trim(),
      description: draftDescription.trim(),
      category: draftCategory.trim() || "general",
    });
  }

  function handleImport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!packText.trim()) return;
    onImportPack(packText, certify, install);
  }

  return (
    <section
      className="alan-library"
      lang={locale}
      dir={direction(locale)}
      aria-labelledby="alan-library-title"
    >
      <header className="alan-library-header">
        <div>
          <p className="alan-library-eyebrow">{c.eyebrow}</p>
          <h1 id="alan-library-title">{c.title}</h1>
        </div>
        <button type="button" className="alan-library-button alan-library-button-quiet" onClick={onRefresh}>
          {c.refresh}
        </button>
      </header>
      <div className="alan-library-tabs" role="tablist" aria-label={c.title}>
        {LIBRARY_TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={state.tab === tab}
            className={state.tab === tab ? "alan-library-tab alan-library-tab-active" : "alan-library-tab"}
            onClick={() => onTab(tab)}
          >
            {c.tabs[tab]}
          </button>
        ))}
      </div>
      {state.notice ? (
        <p className="alan-library-notice" role="status" aria-live="polite">
          {state.notice}
        </p>
      ) : null}
      {state.error ? (
        <div
          className={
            state.error instanceof LibraryApiError && state.error.refusal
              ? "alan-library-alert alan-library-refusal"
              : "alan-library-alert"
          }
          role="alert"
          data-refusal-code={state.error instanceof LibraryApiError ? state.error.code : undefined}
        >
          <strong>
            {state.error instanceof LibraryApiError && state.error.refusal
              ? c.refusalTitle
              : c.errorTitle}
          </strong>
          <p>{libraryErrorText(state.error, locale)}</p>
        </div>
      ) : null}
      {state.loading ? (
        <p className="alan-library-state" role="status" aria-busy="true">
          {c.loading}
        </p>
      ) : null}

      {!state.loading && state.tab === "library" ? (
        <div className="alan-library-panel" role="tabpanel" aria-label={c.tabs.library}>
          <form className="alan-library-draft" onSubmit={handleDraft}>
            <h2>{c.draftTitle}</h2>
            <div className="alan-library-form-row">
              <label className="alan-library-field">
                <span>{c.name}</span>
                <input
                  value={draftName}
                  onChange={(event) => setDraftName(event.target.value)}
                  maxLength={120}
                  required
                />
              </label>
              <label className="alan-library-field">
                <span>{c.category}</span>
                <input
                  value={draftCategory}
                  onChange={(event) => setDraftCategory(event.target.value)}
                  maxLength={60}
                />
              </label>
            </div>
            <label className="alan-library-field">
              <span>{c.description}</span>
              <textarea
                value={draftDescription}
                onChange={(event) => setDraftDescription(event.target.value)}
                rows={2}
                maxLength={600}
              />
            </label>
            <button type="submit" className="alan-library-button" disabled={state.busy}>
              {state.busy ? c.working : c.draftAction}
            </button>
          </form>
          {state.skills.length === 0 ? (
            <p className="alan-library-empty">{c.empty}</p>
          ) : (
            <ul className="alan-library-list" aria-label={c.tabs.library}>
              {state.skills.map((skill) => (
                <li key={skill.skill_id} className="alan-library-card" data-skill-id={skill.skill_id}>
                  <div>
                    <h3>{skill.name ?? skill.skill_id}</h3>
                    <p>{skill.description ?? c.unknown}</p>
                    <p className="alan-library-chips">
                      <Badge>{skillStatusLabel(skill.status, locale)}</Badge>
                      {skill.category ? <Badge>{skill.category}</Badge> : null}
                      {skill.version ? <Badge>v{skill.version}</Badge> : null}
                      {skill.protected_core ? <Badge tone="warn">{c.protectedCore}</Badge> : null}
                    </p>
                  </div>
                  <button
                    type="button"
                    className="alan-library-button alan-library-button-quiet"
                    onClick={() => onOpen(skill.skill_id)}
                  >
                    {c.open}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {state.selected ? (
            <SkillDetailPanel
              key={state.selected.skill_id}
              skill={state.selected}
              locale={locale}
              busy={state.busy}
              onClose={onCloseSkill}
              onPromote={onPromote}
              onRollback={onRollback}
            />
          ) : null}
        </div>
      ) : null}

      {!state.loading && state.tab === "curator" ? (
        <div className="alan-library-panel" role="tabpanel" aria-label={c.tabs.curator}>
          <h2>{c.curatorTitle}</h2>
          <p>
            {(state.curator?.stale_candidates ?? []).length} {c.stale} ·{" "}
            {(state.curator?.duplicates ?? []).length} {c.duplicates}
          </p>
          {curatorSkills.length === 0 ? (
            <p className="alan-library-empty">{c.empty}</p>
          ) : (
            <ul className="alan-library-list">
              {curatorSkills.map((skill) => (
                <li
                  key={skill.skill_id}
                  className="alan-library-card"
                  data-skill-id={skill.skill_id}
                >
                  <div>
                    <h3>{skill.name ?? skill.skill_id}</h3>
                    <p className="alan-library-chips">
                      <Badge>{skillStatusLabel(skill.status, locale)}</Badge>
                      {(state.curator?.stale_candidates ?? []).includes(skill.skill_id) ? (
                        <Badge tone="warn">{c.stale}</Badge>
                      ) : null}
                    </p>
                    <p>
                      {String(skill.category ?? "")} · v{String(skill.version ?? "1")}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
          {(state.curator?.duplicates ?? []).length > 0 ? (
            <div className="alan-library-block">
              <h3>{c.duplicates}</h3>
              <ul>
                {(state.curator?.duplicates ?? []).map((group, index) => (
                  <li key={index}>
                    {group.name ?? ""}: {(group.skill_ids ?? []).join(", ")}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {!state.loading && state.tab === "marketplace" ? (
        <div className="alan-library-panel" role="tabpanel" aria-label={c.tabs.marketplace}>
          <h2>{c.marketplaceTitle}</h2>
          {state.packsError ? (
            <p className="alan-library-note" role="note">
              {c.marketplaceUnavailable}
            </p>
          ) : state.packs.length === 0 ? (
            <p className="alan-library-empty">{c.packs}: —</p>
          ) : (
            <ul className="alan-library-list">
              {state.packs.map((pack) => (
                <li key={`${pack.pack_id}-${pack.version ?? ""}`} className="alan-library-card">
                  <div>
                    <h3>{pack.title ?? pack.pack_id}</h3>
                    <p>
                      {pack.pack_id} · v{pack.version ?? "1"} · {pack.scope ?? ""}
                    </p>
                    <p className="alan-library-chips">
                      <Badge>{`${(pack.skills ?? []).length} ${c.count}`}</Badge>
                      {pack.key_id ? <Badge>{pack.key_id}</Badge> : null}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <form className="alan-library-draft" onSubmit={handleImport}>
            <h3>{c.importTitle}</h3>
            <p>{c.importBody}</p>
            <label className="alan-library-field">
              <span>JSON</span>
              <textarea
                value={packText}
                onChange={(event) => setPackText(event.target.value)}
                rows={5}
                spellCheck={false}
              />
            </label>
            <label className="alan-library-check">
              <input type="checkbox" checked={certify} onChange={(event) => setCertify(event.target.checked)} />
              <span>{c.certify}</span>
            </label>
            <label className="alan-library-check">
              <input type="checkbox" checked={install} onChange={(event) => setInstall(event.target.checked)} />
              <span>{c.install}</span>
            </label>
            <button type="submit" className="alan-library-button" disabled={state.busy || !packText.trim()}>
              {state.busy ? c.working : c.importAction}
            </button>
          </form>
        </div>
      ) : null}
    </section>
  );
}

export function LibrarySurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: LibrarySurfaceProps): ReactElement {
  const api = useMemo(
    () => createLibraryApi({ fetchImpl, baseUrl, readCsrf }),
    [fetchImpl, baseUrl, readCsrf],
  );
  const [state, setState] = useState<LibraryViewState>({
    tab: "library",
    loading: true,
    busy: false,
    error: null,
    packsError: null,
    skills: [],
    curator: null,
    selected: null,
    packs: [],
    notice: null,
  });

  const refresh = useMemo(
    () => async () => {
      setState((prev) => ({ ...prev, loading: true, error: null, packsError: null, notice: null }));
      try {
        const [skills, curator] = await Promise.all([api.listSkills(), api.curator()]);
        let packs: MarketplacePack[] = [];
        let packsError: unknown = null;
        try {
          packs = await api.listPacks();
        } catch (err) {
          packsError = err;
        }
        setState((prev) => ({
          ...prev,
          loading: false,
          skills,
          curator,
          packs,
          packsError,
        }));
      } catch (err) {
        setState((prev) => ({ ...prev, loading: false, error: err }));
      }
    },
    [api],
  );

  useEffect(() => {
    void refresh();
  }, [refresh, actor.actorId]);

  async function runBusy(task: () => Promise<void>): Promise<void> {
    setState((prev) => ({ ...prev, busy: true, error: null, notice: null }));
    try {
      await task();
    } catch (err) {
      setState((prev) => ({ ...prev, busy: false, error: err }));
      return;
    }
    setState((prev) => ({ ...prev, busy: false }));
  }

  return (
    <LibraryView
      state={state}
      locale={locale}
      onTab={(tab) => setState((prev) => ({ ...prev, tab, error: null, notice: null }))}
      onRefresh={() => {
        void refresh();
      }}
      onOpen={(skillId) => {
        void runBusy(async () => {
          const selected = await api.getSkill(skillId);
          setState((prev) => ({ ...prev, selected }));
        });
      }}
      onDraft={(input) => {
        void runBusy(async () => {
          const created = await api.draftSkill(input);
          const skills = await api.listSkills();
          setState((prev) => ({
            ...prev,
            skills,
            selected: created,
            notice: `${created.name ?? created.skill_id} — ${skillStatusLabel(created.status, locale)}`,
          }));
        });
      }}
      onPromote={(skillId, note) => {
        void runBusy(async () => {
          await api.promoteSkill(skillId, note);
          const [selected, skills] = await Promise.all([api.getSkill(skillId), api.listSkills()]);
          setState((prev) => ({ ...prev, selected, skills, notice: skillStatusLabel(selected.status, locale) }));
        });
      }}
      onRollback={(skillId, note) => {
        void runBusy(async () => {
          await api.rollbackSkill(skillId, note);
          const [selected, skills] = await Promise.all([api.getSkill(skillId), api.listSkills()]);
          setState((prev) => ({ ...prev, selected, skills, notice: skillStatusLabel(selected.status, locale) }));
        });
      }}
      onImportPack={(raw, certify, install) => {
        void runBusy(async () => {
          let parsed: unknown;
          try {
            parsed = JSON.parse(raw);
          } catch {
            throw new LibraryApiError("INVALID_REQUEST", 0, false);
          }
          await api.importPack(parsed, certify, install);
          let packs: MarketplacePack[] = [];
          let packsError: unknown = null;
          try {
            packs = await api.listPacks();
          } catch (err) {
            packsError = err;
          }
          setState((prev) => ({ ...prev, packs, packsError, notice: copy(locale).imported }));
        });
      }}
      onCloseSkill={() => setState((prev) => ({ ...prev, selected: null }))}
    />
  );
}
