import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactElement, type ReactNode } from "react";

import { plainErrorMessage, type FetchLike } from "../../api";
import { direction, type Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import "./connect-admin.css";

export const DEFAULT_CONNECT_ADMIN_BASE_URL = "/api/enterprise/v1";

export type ConnectAdminTab =
  | "access"
  | "audit"
  | "usage"
  | "group"
  | "compliance"
  | "connectors";
export const CONNECT_ADMIN_TABS: readonly ConnectAdminTab[] = [
  "access",
  "audit",
  "usage",
  "group",
  "compliance",
  "connectors",
];

export interface ConnectAdminSurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
}

export interface AdminReceipt {
  status?: string;
  dual_control_required?: boolean;
  requires_second_approver?: boolean;
  applied?: boolean;
  message?: string;
  approval?: { id?: string; status?: string; [key: string]: unknown };
  [key: string]: unknown;
}

export interface GroupBenchmarkMetric {
  cells?: Array<{
    school_id?: string;
    value?: number | null;
    suppressed?: boolean;
    missing?: boolean;
  }>;
  group_total?: number | null;
  suppressed_cells?: number;
}

export interface GroupBenchmarkResponse {
  threshold?: number;
  school_count?: number;
  metrics?: Record<string, GroupBenchmarkMetric>;
  aggregate_only?: boolean;
  no_reidentification?: boolean;
  [key: string]: unknown;
}

export interface ConnectAdminState {
  tab: ConnectAdminTab;
  loading: boolean;
  busy: boolean;
  error: unknown;
  sectionNote: string | null;
  accessMatrix: Record<string, unknown> | null;
  standingRules: Record<string, unknown> | null;
  audit: Record<string, unknown> | null;
  outbox: unknown[] | null;
  usage: Record<string, unknown> | null;
  retention: unknown[] | null;
  schools: Array<Record<string, unknown>> | null;
  benchmarks: GroupBenchmarkResponse | null;
  compliance: Record<string, unknown> | null;
  drills: unknown[] | null;
  connectors: Record<string, unknown> | null;
  staged: AdminReceipt | null;
}

interface Copy {
  eyebrow: string;
  title: string;
  tabs: Record<ConnectAdminTab, string>;
  loading: string;
  refresh: string;
  working: string;
  accessTitle: string;
  accessIntro: string;
  roles: string;
  domains: string;
  evaluated: string;
  allowed: string;
  denied: string;
  standingRules: string;
  nobody: string;
  auditTitle: string;
  chainVerified: string;
  eventCount: string;
  recentEvents: string;
  breakGlass: string;
  technicalDetails: string;
  outboxTitle: string;
  outboxEmpty: string;
  usageTitle: string;
  billing: string;
  limits: string;
  flags: string;
  killSwitch: string;
  retentionTitle: string;
  retentionClass: string;
  retentionDays: string;
  stageRetention: string;
  stageFlagTitle: string;
  flagName: string;
  flagEnabled: string;
  stageFlag: string;
  stageKillTitle: string;
  killEngaged: string;
  killReason: string;
  stageKill: string;
  stagedTitle: string;
  stagedBody: string;
  appliedNo: string;
  dualApproval: string;
  approvalId: string;
  approvalStatus: string;
  groupTitle: string;
  groupIntro: string;
  schools: string;
  benchmarks: string;
  suppressed: string;
  missing: string;
  groupTotal: string;
  smallCell: string;
  noReidentification: string;
  complianceTitle: string;
  certification: string;
  securityFindings: string;
  drillsTitle: string;
  drillsNote: string;
  connectorsTitle: string;
  connectorsNote: string;
  connectorsLiveNote: string;
  connectorsOutbox: string;
  connectorsHandlers: string;
  connectorsWorker: string;
  connectorsWorkerRunning: string;
  connectorsWorkerStopped: string;
  connectorsEventsSeen: string;
  connectorStatusConfigured: string;
  connectorStatusNotConfigured: string;
  connectorVerified: string;
  connectorExecution: string;
  refusalTitle: string;
  errorTitle: string;
  secretNote: string;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    eyebrow: "Connect & admin",
    title: "School settings",
    tabs: {
      access: "Access & rules",
      audit: "Activity & deliveries",
      usage: "Usage & settings",
      group: "Group console",
      compliance: "Compliance",
      connectors: "Connectors",
    },
    loading: "Loading admin view…",
    refresh: "Refresh",
    working: "Working…",
    accessTitle: "Who can access what",
    accessIntro:
      "Review what each school role can see and do.",
    roles: "Roles",
    domains: "Types of school information",
    evaluated: "Your access",
    allowed: "Allowed",
    denied: "Not allowed",
    standingRules: "Standing rules",
    nobody: "Nothing to show for your role yet.",
    auditTitle: "Activity, emergency access and deliveries",
    chainVerified: "Audit chain verified",
    eventCount: "Recorded events",
    recentEvents: "Recent events",
    breakGlass: "Emergency access log",
    technicalDetails: "Technical details",
    outboxTitle: "Delivery history",
    outboxEmpty: "No deliveries to show yet.",
    usageTitle: "Usage, feature flags and kill switch",
    billing: "Billing and budget",
    limits: "Tenant limits",
    flags: "Feature flags",
    killSwitch: "Kill switch",
    retentionTitle: "Retention policies",
    retentionClass: "Data class",
    retentionDays: "Retention days (30–3650)",
    stageRetention: "Stage retention change",
    stageFlagTitle: "Change a feature flag",
    flagName: "Flag name",
    flagEnabled: "Enabled",
    stageFlag: "Stage flag change",
    stageKillTitle: "Kill switch change",
    killEngaged: "Engage kill switch",
    killReason: "Reason",
    stageKill: "Stage kill switch change",
    stagedTitle: "Change staged for approval",
    stagedBody: "Nothing is applied yet. Two distinct named approvers must approve this change in the Gate.",
    appliedNo: "Applied now",
    dualApproval: "Dual control required",
    approvalId: "Approval ID",
    approvalStatus: "Approval status",
    groupTitle: "Group console",
    groupIntro:
      "Group views are aggregate only. Small cells are suppressed so no student or staff member can be re-identified.",
    schools: "Registered schools",
    benchmarks: "Aggregate benchmarks",
    suppressed: "Suppressed (small cell)",
    missing: "No data yet",
    groupTotal: "Group total",
    smallCell: "Small-cell suppression is applied before any total or cell is shown.",
    noReidentification: "No re-identification",
    complianceTitle: "Compliance pack, findings and DR drills",
    certification: "Certification status",
    securityFindings: "Security findings",
    drillsTitle: "Restore / DR drills",
    drillsNote: "Only recorded drills are shown; no drill result is invented.",
    connectorsTitle: "Connector and data health",
    connectorsNote:
      "Live school connectors, sync freshness, schema-drift and error-budget feeds are not connected in this deployment yet. Connector setup and health reporting arrive with the integration pack; nothing here is simulated.",
    connectorsLiveNote:
      "Connector status comes from this deployment's configuration and the background event worker. No credentials or secret values are ever shown.",
    connectorsOutbox: "Outbox delivery health",
    connectorsHandlers: "Supported delivery actions",
    connectorsWorker: "Background event worker",
    connectorsWorkerRunning: "Running",
    connectorsWorkerStopped: "Not running",
    connectorsEventsSeen: "Events observed",
    connectorStatusConfigured: "Configured",
    connectorStatusNotConfigured: "Not configured",
    connectorVerified: "Observed live activity",
    connectorExecution: "Execution path",
    refusalTitle: "That action is blocked for now",
    errorTitle: "That could not be completed",
    secretNote: "Secrets are never shown here. Credentials are referenced by environment variable name only.",
  },
  ar: {
    eyebrow: "الاتصال والإدارة",
    title: "ضوابط المدرسة ولوحة المجموعة",
    tabs: {
      access: "الوصول والقواعد",
      audit: "التدقيق والصادر",
      usage: "الاستخدام والأعلام والاحتفاظ",
      group: "لوحة المجموعة",
      compliance: "الامتثال",
      connectors: "الموصلات",
    },
    loading: "جارٍ تحميل عرض الإدارة…",
    refresh: "تحديث",
    working: "جارٍ العمل…",
    accessTitle: "مصفوفة الوصول والقواعد الدائمة",
    accessIntro:
      "الوصول مشتق من دورك ومدرستك المسجلين. تبقى الالتزامات وأقنعة الحقول وفئات البيانات ظاهرة.",
    roles: "الأدوار",
    domains: "المجالات وفئات البيانات",
    evaluated: "المقيّم لك",
    allowed: "مسموح",
    denied: "غير مسموح",
    standingRules: "القواعد الدائمة",
    nobody: "لا شيء لعرضه لدورك بعد.",
    auditTitle: "التدقيق وسجل الطوارئ والصادر",
    chainVerified: "تم التحقق من سلسلة التدقيق",
    eventCount: "الأحداث المسجلة",
    recentEvents: "الأحداث الأخيرة",
    breakGlass: "سجل الطوارئ",
    technicalDetails: "التفاصيل التقنية",
    outboxTitle: "سجل التسليم",
    outboxEmpty: "لم تُحفظ أي إرسالات خارجية بعد.",
    usageTitle: "الاستخدام وأعلام الميزات ومفتاح الإيقاف",
    billing: "الفوترة والميزانية",
    limits: "حدود المستأجر",
    flags: "أعلام الميزات",
    killSwitch: "مفتاح الإيقاف",
    retentionTitle: "سياسات الاحتفاظ",
    retentionClass: "فئة البيانات",
    retentionDays: "أيام الاحتفاظ (30–3650)",
    stageRetention: "حفظ تغيير الاحتفاظ للموافقة",
    stageFlagTitle: "تغيير علم ميزة",
    flagName: "اسم العلم",
    flagEnabled: "مفعّل",
    stageFlag: "حفظ تغيير العلم للموافقة",
    stageKillTitle: "تغيير مفتاح الإيقاف",
    killEngaged: "تفعيل مفتاح الإيقاف",
    killReason: "السبب",
    stageKill: "حفظ تغيير مفتاح الإيقاف للموافقة",
    stagedTitle: "تم حفظ التغيير للموافقة",
    stagedBody: "لم يُطبّق شيء بعد. يجب أن يوافق موافقان معتمدان مختلفان على هذا التغيير في البوابة.",
    appliedNo: "مطبق الآن",
    dualApproval: "يتطلب تحكماً مزدوجاً",
    approvalId: "رقم الموافقة",
    approvalStatus: "حالة الموافقة",
    groupTitle: "لوحة المجموعة",
    groupIntro:
      "عروض المجموعة إجمالية فقط. تُخفى الخلايا الصغيرة حتى لا يمكن إعادة تحديد أي طالب أو موظف.",
    schools: "المدارس المسجلة",
    benchmarks: "المقارنات الإجمالية",
    suppressed: "مخفية (خلية صغيرة)",
    missing: "لا توجد بيانات بعد",
    groupTotal: "إجمالي المجموعة",
    smallCell: "يُطبّق إخفاء الخلايا الصغيرة قبل عرض أي إجمالي أو خلية.",
    noReidentification: "لا إعادة تحديد",
    complianceTitle: "حزمة الامتثال والنتائج وتمارين التعافي",
    certification: "حالة الاعتماد",
    securityFindings: "نتائج الأمان",
    drillsTitle: "تمارين الاستعادة / التعافي",
    drillsNote: "تُعرض التمارين المسجلة فقط؛ لا تُختلق نتائج.",
    connectorsTitle: "صحة الموصلات والبيانات",
    connectorsNote:
      "موصلات المدارس الحية وتحديث المزامنة وانحراف المخطط وميزانية الأخطاء غير متصلة في هذا النشر بعد. يأتي إعداد الموصلات وتقارير صحتها مع حزمة التكامل؛ لا شيء هنا محاكى.",
    connectorsLiveNote:
      "تأتي حالة الموصلات من إعداد هذا النشر ومن عامل الأحداث الخلفي. لا تُعرض بيانات اعتماد أو قيم سرية أبداً.",
    connectorsOutbox: "صحة تسليم الصادر",
    connectorsHandlers: "معالجات الصادر المسجلة",
    connectorsWorker: "عامل الأحداث الخلفي",
    connectorsWorkerRunning: "يعمل",
    connectorsWorkerStopped: "لا يعمل",
    connectorsEventsSeen: "الأحداث الملاحظة",
    connectorStatusConfigured: "مُهيّأ",
    connectorStatusNotConfigured: "غير مُهيّأ",
    connectorVerified: "نشاط مباشر مُلاحظ",
    connectorExecution: "مسار التنفيذ",
    refusalTitle: "هذا الإجراء محجوب حالياً",
    errorTitle: "تعذر إكمال ذلك",
    secretNote: "لا تُعرض الأسرار هنا أبداً. تُشار إلى بيانات الاعتماد باسم متغير البيئة فقط.",
  },
};

function copy(locale: Locale): Copy {
  return COPY[locale === "ar" ? "ar" : "en"];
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

export class ConnectAdminApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly refusal: boolean;

  constructor(code: string, status: number, refusal: boolean) {
    super(code);
    this.name = "ConnectAdminApiError";
    this.code = code;
    this.status = status;
    this.refusal = refusal;
  }
}

export function connectAdminErrorText(error: unknown, locale: Locale): string {
  const code = error instanceof ConnectAdminApiError ? error.code : "UNKNOWN_ERROR";
  const known: Record<string, { en: string; ar: string }> = {
    FORBIDDEN: {
      en: "Your role does not allow viewing or changing this admin section.",
      ar: "دورك لا يسمح بعرض أو تغيير قسم الإدارة هذا.",
    },
    TENANT_DENIED: {
      en: "That record belongs to a different school or group than your session.",
      ar: "هذا السجل يخص مدرسة أو مجموعة مختلفة عن جلستك.",
    },
    NO_EVIDENCE: {
      en: "No aggregate data is available for your group yet.",
      ar: "لا توجد بيانات إجمالية متاحة لمجموعتك بعد.",
    },
    NO_EVIDENCE_GROUP: {
      en: "No aggregate data is available for your group yet.",
      ar: "لا توجد بيانات إجمالية متاحة لمجموعتك بعد.",
    },
    INVALID_REQUEST: {
      en: "The request is incomplete or not valid. Check the fields and try again.",
      ar: "الطلب غير مكتمل أو غير صالح. تحقق من الحقول وحاول مرة أخرى.",
    },
    GATE_BLOCKED: {
      en: "The change could not be staged for approval. Review the request and try again.",
      ar: "تعذر حفظ التغيير للموافقة. راجع الطلب وحاول مرة أخرى.",
    },
    ADMIN_CHANGE_REFUSED: {
      en: "The change could not be staged for approval. Review the request and try again.",
      ar: "تعذر حفظ التغيير للموافقة. راجع الطلب وحاول مرة أخرى.",
    },
    AUTH_REQUIRED: { en: "Sign in to continue.", ar: "يرجى تسجيل الدخول للمتابعة." },
  };
  const entry = known[code];
  if (entry) return locale === "ar" ? entry.ar : entry.en;
  return plainErrorMessage(code, locale, null) || copy(locale).errorTitle;
}

function errorFromResponse(payload: unknown, status: number): ConnectAdminApiError {
  const root = asRecord(payload);
  const detail = asRecord(root?.detail);
  const source = detail ?? root ?? {};
  const raw = source.code ?? root?.code;
  let code =
    typeof raw === "string" && raw.trim() ? raw.trim().toUpperCase() : status === 401 ? "AUTH_REQUIRED" : "UNKNOWN_ERROR";
  if (status === 403 && !code.includes("FORBIDDEN") && !code.includes("TENANT")) code = "FORBIDDEN";
  const refusal = status === 403 || status === 422 || status === 409 || /REFUS|GATE|ADMIN_CHANGE|ACL|TENANT|FORBIDDEN|NO_EVIDENCE/.test(code);
  return new ConnectAdminApiError(code, status, refusal);
}

export interface ConnectAdminApi {
  get(path: string): Promise<unknown>;
  post(path: string, body: unknown): Promise<AdminReceipt>;
}

export function createConnectAdminApi(options: {
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
} = {}): ConnectAdminApi {
  const base = (options.baseUrl ?? DEFAULT_CONNECT_ADMIN_BASE_URL).replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const readCsrf = options.readCsrf ?? (() => defaultReadCookie("alan_csrf"));

  async function request(path: string, method: "GET" | "POST", body?: unknown): Promise<unknown> {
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
      throw new ConnectAdminApiError("NETWORK_ERROR", 0, false);
    }
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) throw errorFromResponse(payload, response.status);
    if (payload === null) throw new ConnectAdminApiError("INVALID_RESPONSE", response.status, false);
    return payload;
  }

  return {
    get(path) {
      return request(path, "GET");
    },
    async post(path, body) {
      return (await request(path, "POST", body)) as AdminReceipt;
    },
  };
}

function ScalarList({ items }: { items: unknown[] }): ReactElement {
  return (
    <ul className="alan-admin-list">
      {items.map((item, index) => (
        <li key={index}>
          {typeof item === "string" || typeof item === "number" || typeof item === "boolean"
            ? String(item)
            : JSON.stringify(item)}
        </li>
      ))}
    </ul>
  );
}

function JsonBlock({ value, label }: { value: unknown; label: string }): ReactElement {
  return (
    <details className="alan-admin-technical">
      <summary>{label}</summary>
      <pre className="alan-admin-pre">{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

function ValueSummary({ value }: { value: ReactNode }): ReactElement {
  return <dd>{value}</dd>;
}

function stagedSummary(receipt: AdminReceipt, locale: Locale): ReactElement {
  const c = copy(locale);
  return (
    <section className="alan-admin-receipt" role="status" aria-live="polite" aria-label={c.stagedTitle}>
      <h3>{c.stagedTitle}</h3>
      <p>{receipt.message ?? c.stagedBody}</p>
      <dl className="alan-admin-facts">
        <dt>{c.appliedNo}</dt>
        <ValueSummary value={receipt.applied === true ? "yes" : "no"} />
        <dt>{c.dualApproval}</dt>
        <ValueSummary value={receipt.dual_control_required ? "yes" : "no"} />
        <dt>{c.approvalId}</dt>
        <ValueSummary value={receipt.approval?.id ?? "—"} />
        <dt>{c.approvalStatus}</dt>
        <ValueSummary value={String(receipt.approval?.status ?? receipt.status ?? "—")} />
      </dl>
    </section>
  );
}

export function AccessPanel({
  state,
  locale,
}: {
  state: ConnectAdminState;
  locale: Locale;
}): ReactElement {
  const c = copy(locale);
  const matrix = state.accessMatrix ?? {};
  const roles = Array.isArray(matrix.roles) ? (matrix.roles as unknown[]) : [];
  const domains = asRecord(matrix.domains) ?? {};
  const evaluated = asRecord(matrix.evaluated_for_actor) ?? {};
  const rules = asRecord(state.standingRules ?? {}) ?? {};
  const ruleList = Array.isArray(rules.rules) ? (rules.rules as unknown[]) : [];
  return (
    <div className="alan-admin-panel" role="tabpanel" aria-label={c.tabs.access}>
      <h2>{c.accessTitle}</h2>
      <p className="alan-admin-intro">{c.accessIntro}</p>
      <div className="alan-admin-grid">
        <section className="alan-admin-card">
          <h3>{c.roles}</h3>
          {roles.length === 0 ? <p className="alan-admin-empty">{c.nobody}</p> : <ScalarList items={roles} />}
        </section>
        <section className="alan-admin-card">
          <h3>{c.evaluated}</h3>
          {Object.keys(evaluated).length === 0 ? (
            <p className="alan-admin-empty">{c.nobody}</p>
          ) : (
            <ul className="alan-admin-list">
              {Object.entries(evaluated).map(([domain, allowed]) => (
                <li key={domain} data-domain={domain}>
                  {domain}: <strong>{allowed ? c.allowed : c.denied}</strong>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section className="alan-admin-card">
          <h3>{c.domains}</h3>
          {Object.keys(domains).length === 0 ? (
            <p className="alan-admin-empty">{c.nobody}</p>
          ) : (
            <ul className="alan-admin-list">
              {Object.entries(domains).map(([domain, dataClass]) => (
                <li key={domain}>
                  {domain}: {String(dataClass)}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <section className="alan-admin-card">
        <h3>{c.standingRules}</h3>
        {ruleList.length === 0 ? <JsonBlock label={c.technicalDetails} value={rules} /> : <JsonBlock label={c.technicalDetails} value={ruleList} />}
      </section>
    </div>
  );
}

export function AuditPanel({
  state,
  locale,
}: {
  state: ConnectAdminState;
  locale: Locale;
}): ReactElement {
  const c = copy(locale);
  const audit = asRecord(state.audit ?? {}) ?? {};
  const auditCore = asRecord(audit.audit) ?? audit;
  const recent = Array.isArray(auditCore.recent) ? (auditCore.recent as unknown[]) : [];
  const breakGlass = Array.isArray(audit.break_glass_log)
    ? (audit.break_glass_log as unknown[])
    : Array.isArray(auditCore.break_glass_log)
      ? (auditCore.break_glass_log as unknown[])
      : [];
  const outbox = state.outbox ?? [];
  return (
    <div className="alan-admin-panel" role="tabpanel" aria-label={c.tabs.audit}>
      <h2>{c.auditTitle}</h2>
      <div className="alan-admin-grid">
        <section className="alan-admin-card">
          <h3>{c.chainVerified}</h3>
          <p>{String(auditCore?.chain_verified ?? "—")}</p>
          <p>
            {c.eventCount}: {String(auditCore?.event_count ?? 0)}
          </p>
        </section>
        <section className="alan-admin-card">
          <h3>{c.breakGlass}</h3>
          {breakGlass.length === 0 ? <p className="alan-admin-empty">{c.nobody}</p> : <JsonBlock label={c.technicalDetails} value={breakGlass} />}
        </section>
      </div>
      <section className="alan-admin-card">
        <h3>{c.recentEvents}</h3>
        {recent.length === 0 ? <p className="alan-admin-empty">{c.nobody}</p> : <JsonBlock label={c.technicalDetails} value={recent.slice(0, 10)} />}
      </section>
      <section className="alan-admin-card">
        <h3>{c.outboxTitle}</h3>
        {outbox.length === 0 ? <p className="alan-admin-empty">{c.outboxEmpty}</p> : <JsonBlock label={c.technicalDetails} value={outbox} />}
      </section>
    </div>
  );
}

export function UsagePanel({
  state,
  locale,
  onRetention,
  onFeatureFlag,
  onKillSwitch,
}: {
  state: ConnectAdminState;
  locale: Locale;
  onRetention: (dataClass: string, days: number) => void;
  onFeatureFlag: (flag: string, enabled: boolean) => void;
  onKillSwitch: (engaged: boolean, reason: string) => void;
}): ReactElement {
  const c = copy(locale);
  const usage = asRecord(state.usage ?? {}) ?? {};
  const billing = asRecord(usage.billing) ?? {};
  const limits = asRecord(usage.tenant_limits) ?? {};
  const flags = asRecord(usage.feature_flags) ?? {};
  const killSwitch = asRecord(usage.kill_switch) ?? {};
  const retention = state.retention ?? [];
  const [dataClass, setDataClass] = useState("D2");
  const [days, setDays] = useState(365);
  const [flag, setFlag] = useState("enterprise.today.v1");
  const [enabled, setEnabled] = useState(true);
  const [engaged, setEngaged] = useState(false);
  const [reason, setReason] = useState("");

  return (
    <div className="alan-admin-panel" role="tabpanel" aria-label={c.tabs.usage}>
      <h2>{c.usageTitle}</h2>
      <p className="alan-admin-note">{c.secretNote}</p>
      <div className="alan-admin-grid">
        <section className="alan-admin-card">
          <h3>{c.billing}</h3>
          <JsonBlock label={c.technicalDetails} value={billing} />
        </section>
        <section className="alan-admin-card">
          <h3>{c.limits}</h3>
          <JsonBlock label={c.technicalDetails} value={limits} />
        </section>
        <section className="alan-admin-card">
          <h3>{c.flags}</h3>
          {Object.keys(flags).length === 0 ? <p className="alan-admin-empty">{c.nobody}</p> : <JsonBlock label={c.technicalDetails} value={flags} />}
        </section>
        <section className="alan-admin-card">
          <h3>{c.killSwitch}</h3>
          <JsonBlock label={c.technicalDetails} value={killSwitch} />
        </section>
      </div>
      {state.staged ? stagedSummary(state.staged, locale) : null}
      <div className="alan-admin-forms">
        <form
          className="alan-admin-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onFeatureFlag(flag.trim(), enabled);
          }}
        >
          <h3>{c.stageFlagTitle}</h3>
          <label className="alan-admin-field">
            <span>{c.flagName}</span>
            <input value={flag} onChange={(event) => setFlag(event.target.value)} maxLength={120} />
          </label>
          <label className="alan-admin-check">
            <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
            <span>{c.flagEnabled}</span>
          </label>
          <button type="submit" className="alan-admin-button" disabled={state.busy || !flag.trim()}>
            {state.busy ? c.working : c.stageFlag}
          </button>
        </form>
        <form
          className="alan-admin-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onKillSwitch(engaged, reason.trim());
          }}
        >
          <h3>{c.stageKillTitle}</h3>
          <label className="alan-admin-check">
            <input type="checkbox" checked={engaged} onChange={(event) => setEngaged(event.target.checked)} />
            <span>{c.killEngaged}</span>
          </label>
          <label className="alan-admin-field">
            <span>{c.killReason}</span>
            <input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
          </label>
          <button type="submit" className="alan-admin-button" disabled={state.busy}>
            {state.busy ? c.working : c.stageKill}
          </button>
        </form>
        <form
          className="alan-admin-form"
          onSubmit={(event: FormEvent<HTMLFormElement>) => {
            event.preventDefault();
            onRetention(dataClass, days);
          }}
        >
          <h3>{c.retentionTitle}</h3>
          <label className="alan-admin-field">
            <span>{c.retentionClass}</span>
            <select value={dataClass} onChange={(event) => setDataClass(event.target.value)}>
              {["D0", "D1", "D2", "D3", "D4"].map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label className="alan-admin-field">
            <span>{c.retentionDays}</span>
            <input
              type="number"
              min={30}
              max={3650}
              value={days}
              onChange={(event) => setDays(Number(event.target.value))}
            />
          </label>
          <button type="submit" className="alan-admin-button" disabled={state.busy}>
            {state.busy ? c.working : c.stageRetention}
          </button>
        </form>
      </div>
      <section className="alan-admin-card">
        <h3>{c.retentionTitle}</h3>
        {retention.length === 0 ? <p className="alan-admin-empty">{c.nobody}</p> : <JsonBlock label={c.technicalDetails} value={retention} />}
      </section>
    </div>
  );
}

export function GroupPanel({
  state,
  locale,
}: {
  state: ConnectAdminState;
  locale: Locale;
}): ReactElement {
  const c = copy(locale);
  const schools = state.schools ?? [];
  const benchmarks = state.benchmarks;
  const metrics = benchmarks?.metrics ?? {};
  return (
    <div className="alan-admin-panel" role="tabpanel" aria-label={c.tabs.group}>
      <h2>{c.groupTitle}</h2>
      <p className="alan-admin-intro">{c.groupIntro}</p>
      <p className="alan-admin-note">
        {c.smallCell} {benchmarks?.no_reidentification ? c.noReidentification : ""}
      </p>
      <section className="alan-admin-card">
        <h3>{c.schools}</h3>
        {schools.length === 0 ? (
          <p className="alan-admin-empty">{c.nobody}</p>
        ) : (
          <ul className="alan-admin-list">
            {schools.map((school, index) => (
              <li key={String(school.school_id ?? index)}>{String(school.name ?? school.school_id ?? "—")}</li>
            ))}
          </ul>
        )}
      </section>
      <section className="alan-admin-card">
        <h3>
          {c.benchmarks}
          {benchmarks?.threshold ? ` · small-cell threshold ${benchmarks.threshold}` : ""}
        </h3>
        {Object.keys(metrics).length === 0 ? (
          <p className="alan-admin-empty">{c.nobody}</p>
        ) : (
          <div className="alan-admin-benchmarks">
            {Object.entries(metrics).map(([metricName, metric]) => (
              <div key={metricName} className="alan-admin-benchmark" data-metric={metricName}>
                <h4>{metricName}</h4>
                <p>
                  {c.groupTotal}:{" "}
                  {metric.group_total === null || metric.group_total === undefined
                    ? c.suppressed
                    : String(metric.group_total)}
                </p>
                <ul className="alan-admin-list">
                  {(metric.cells ?? []).map((cell) => (
                    <li
                      key={String(cell.school_id ?? "")}
                      data-suppressed={cell.suppressed ? "true" : "false"}
                    >
                      {String(cell.school_id ?? "")}:{" "}
                      {cell.suppressed
                        ? c.suppressed
                        : cell.missing
                          ? c.missing
                          : String(cell.value ?? "—")}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

export function CompliancePanel({
  state,
  locale,
}: {
  state: ConnectAdminState;
  locale: Locale;
}): ReactElement {
  const c = copy(locale);
  const compliance = asRecord(state.compliance ?? {}) ?? {};
  const drills = state.drills ?? [];
  return (
    <div className="alan-admin-panel" role="tabpanel" aria-label={c.tabs.compliance}>
      <h2>{c.complianceTitle}</h2>
      <section className="alan-admin-card">
        <h3>{c.certification}</h3>
        <p>{String(compliance.certification_status ?? "—")}</p>
      </section>
      <section className="alan-admin-card">
        <h3>{c.securityFindings}</h3>
        <JsonBlock label={c.technicalDetails} value={compliance.security_findings ?? compliance.findings ?? {}} />
      </section>
      <section className="alan-admin-card">
        <h3>{c.drillsTitle}</h3>
        <p className="alan-admin-note">{c.drillsNote}</p>
        {drills.length === 0 ? <p className="alan-admin-empty">{c.nobody}</p> : <JsonBlock label={c.technicalDetails} value={drills} />}
      </section>
      <section className="alan-admin-card">
        <h3>Pack</h3>
        <JsonBlock label={c.technicalDetails} value={{ ...compliance, security_findings: undefined, drills: undefined }} />
      </section>
    </div>
  );
}

export function ConnectorsPanel({
  state,
  locale,
}: {
  state: ConnectAdminState;
  locale: Locale;
}): ReactElement {
  const c = copy(locale);
  const outbox = state.outbox ?? [];
  const status = asRecord(state.connectors);
  const connectors = Array.isArray(status?.connectors)
    ? (status?.connectors as Array<Record<string, unknown>>).filter(
        (item): item is Record<string, unknown> => asRecord(item) !== null,
      )
    : [];
  const handlers = Array.isArray(status?.outbox_handlers)
    ? (status?.outbox_handlers as unknown[]).map((item) => String(item))
    : [];
  const worker = asRecord(status?.event_worker);
  const hasLive = connectors.length > 0;
  const workerRunning = worker?.running === true;
  const eventsSeen = typeof worker?.event_count === "number" ? worker.event_count : 0;
  return (
    <div className="alan-admin-panel" role="tabpanel" aria-label={c.tabs.connectors}>
      <h2>{c.connectorsTitle}</h2>
      {hasLive ? (
        <>
          <p className="alan-admin-note" role="note" data-connectors-provisioned="true">
            {c.connectorsLiveNote}
          </p>
          <section className="alan-admin-card" data-role="connector-status-list">
            <h3>{c.connectorsTitle}</h3>
            <ul className="alan-admin-connectors">
              {connectors.map((connector) => {
                const configured = connector.status === "configured";
                const connectorId = String(connector.connector_id ?? "");
                return (
                  <li
                    key={connectorId}
                    data-connector-id={connectorId}
                    data-connector-status={String(connector.status ?? "")}
                  >
                    <strong>{String(connector.display_name ?? connectorId)}</strong>{" "}
                    <span className="alan-admin-badge">
                      {configured ? c.connectorStatusConfigured : c.connectorStatusNotConfigured}
                    </span>
                    {connector.verified === true ? (
                      <span className="alan-admin-badge" data-connector-verified="true">
                        {c.connectorVerified}
                      </span>
                    ) : null}
                    <p className="alan-admin-note">{String(connector.note ?? "")}</p>
                    <p className="alan-admin-note">
                      {c.connectorExecution}: {String(connector.execution_path ?? "")}
                    </p>
                  </li>
                );
              })}
            </ul>
          </section>
          <section className="alan-admin-card" data-role="outbox-handlers">
            <h3>{c.connectorsHandlers}</h3>
            {handlers.length === 0 ? (
              <p className="alan-admin-empty">{c.outboxEmpty}</p>
            ) : (
              <ul>
                {handlers.map((name) => (
                  <li key={name}>{name}</li>
                ))}
              </ul>
            )}
          </section>
          <section className="alan-admin-card" data-role="event-worker-status">
            <h3>{c.connectorsWorker}</h3>
            <p>
              {workerRunning ? c.connectorsWorkerRunning : c.connectorsWorkerStopped}
              {" · "}
              {c.connectorsEventsSeen}: {eventsSeen}
            </p>
          </section>
        </>
      ) : (
        <p className="alan-admin-note" role="note" data-connectors-provisioned="false">
          {c.connectorsNote}
        </p>
      )}
      <p className="alan-admin-note">{c.secretNote}</p>
      <section className="alan-admin-card">
        <h3>{c.connectorsOutbox}</h3>
        {outbox.length === 0 ? <p className="alan-admin-empty">{c.outboxEmpty}</p> : <JsonBlock label={c.technicalDetails} value={outbox} />}
      </section>
    </div>
  );
}

export function ConnectAdminView({
  state,
  locale,
  onTab,
  onRefresh,
  onRetention,
  onFeatureFlag,
  onKillSwitch,
}: {
  state: ConnectAdminState;
  locale: Locale;
  onTab: (tab: ConnectAdminTab) => void;
  onRefresh: () => void;
  onRetention: (dataClass: string, days: number) => void;
  onFeatureFlag: (flag: string, enabled: boolean) => void;
  onKillSwitch: (engaged: boolean, reason: string) => void;
}): ReactElement {
  const c = copy(locale);
  return (
    <section
      className="alan-admin"
      lang={locale}
      dir={direction(locale)}
      aria-labelledby="alan-admin-title"
    >
      <header className="alan-admin-header">
        <div>
          <p className="alan-admin-eyebrow">{c.eyebrow}</p>
          <h1 id="alan-admin-title">{c.title}</h1>
        </div>
        <button type="button" className="alan-admin-button alan-admin-button-quiet" onClick={onRefresh}>
          {c.refresh}
        </button>
      </header>
      <div className="alan-admin-tabs" role="tablist" aria-label={c.title}>
        {CONNECT_ADMIN_TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={state.tab === tab}
            className={state.tab === tab ? "alan-admin-tab alan-admin-tab-active" : "alan-admin-tab"}
            onClick={() => onTab(tab)}
          >
            {c.tabs[tab]}
          </button>
        ))}
      </div>
      {state.sectionNote ? (
        <p className="alan-admin-notice" role="status" aria-live="polite">
          {state.sectionNote}
        </p>
      ) : null}
      {state.error ? (
        <div
          className={
            state.error instanceof ConnectAdminApiError && state.error.refusal
              ? "alan-admin-alert alan-admin-refusal"
              : "alan-admin-alert"
          }
          role="alert"
          data-refusal-code={state.error instanceof ConnectAdminApiError ? state.error.code : undefined}
        >
          <strong>
            {state.error instanceof ConnectAdminApiError && state.error.refusal
              ? c.refusalTitle
              : c.errorTitle}
          </strong>
          <p>{connectAdminErrorText(state.error, locale)}</p>
        </div>
      ) : null}
      {state.loading ? (
        <p className="alan-admin-state" role="status" aria-busy="true">
          {c.loading}
        </p>
      ) : null}
      {!state.loading && state.tab === "access" ? <AccessPanel state={state} locale={locale} /> : null}
      {!state.loading && state.tab === "audit" ? <AuditPanel state={state} locale={locale} /> : null}
      {!state.loading && state.tab === "usage" ? (
        <UsagePanel
          state={state}
          locale={locale}
          onRetention={onRetention}
          onFeatureFlag={onFeatureFlag}
          onKillSwitch={onKillSwitch}
        />
      ) : null}
      {!state.loading && state.tab === "group" ? <GroupPanel state={state} locale={locale} /> : null}
      {!state.loading && state.tab === "compliance" ? <CompliancePanel state={state} locale={locale} /> : null}
      {!state.loading && state.tab === "connectors" ? <ConnectorsPanel state={state} locale={locale} /> : null}
    </section>
  );
}

function initialState(): ConnectAdminState {
  return {
    tab: "access",
    loading: true,
    busy: false,
    error: null,
    sectionNote: null,
    accessMatrix: null,
    standingRules: null,
    audit: null,
    outbox: null,
    usage: null,
    retention: null,
    schools: null,
    benchmarks: null,
    compliance: null,
    drills: null,
    connectors: null,
    staged: null,
  };
}

export function ConnectAdminSurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: ConnectAdminSurfaceProps): ReactElement {
  const api = useMemo(
    () => createConnectAdminApi({ fetchImpl, baseUrl, readCsrf }),
    [fetchImpl, baseUrl, readCsrf],
  );
  const [state, setState] = useState<ConnectAdminState>(initialState);

  const loadTab = useCallback(
    async (tab: ConnectAdminTab) => {
      setState((prev) => ({ ...prev, loading: true, error: null, sectionNote: null }));
      const paths: Record<ConnectAdminTab, string[]> = {
        access: ["/admin/access-matrix", "/admin/standing-rules"],
        audit: ["/admin/audit", "/admin/outbox"],
        usage: ["/admin/usage", "/admin/retention"],
        group: ["/group/schools", "/group/benchmarks"],
        compliance: ["/admin/compliance-pack", "/admin/drills"],
        connectors: ["/admin/connectors", "/admin/outbox"],
      };
      const results = await Promise.allSettled(paths[tab].map((path) => api.get(path)));
      const values = results.map((result) => (result.status === "fulfilled" ? result.value : null));
      const rejected = results.filter((result): result is PromiseRejectedResult => result.status === "rejected");
      const firstError = rejected.length > 0 ? rejected[0].reason : null;
      const partial = rejected.length > 0 && values.some((value) => value !== null);
      setState((prev) => {
        const next: ConnectAdminState = {
          ...prev,
          loading: false,
          error: partial ? null : firstError,
          sectionNote: partial && firstError ? connectAdminErrorText(firstError, locale) : null,
        };
        if (tab === "access") {
          next.accessMatrix = asRecord(values[0]);
          next.standingRules = asRecord(values[1]);
        } else if (tab === "audit") {
          next.audit = asRecord(values[0]);
          next.outbox = Array.isArray(values[1]) ? (values[1] as unknown[]) : asRecord(values[1])?.outbox as unknown[] ?? null;
        } else if (tab === "usage") {
          next.usage = asRecord(values[0]);
          next.retention = Array.isArray(values[1])
            ? (values[1] as unknown[])
            : (asRecord(values[1])?.retention_policies as unknown[]) ?? [];
        } else if (tab === "group") {
          next.schools = Array.isArray(asRecord(values[0])?.schools)
            ? (asRecord(values[0])?.schools as Array<Record<string, unknown>>)
            : [];
          next.benchmarks = asRecord(values[1]) as GroupBenchmarkResponse | null;
        } else if (tab === "compliance") {
          next.compliance = asRecord(values[0]);
          next.drills = Array.isArray(asRecord(values[0])?.drills)
            ? (asRecord(values[0])?.drills as unknown[])
            : Array.isArray(asRecord(values[1])?.drills)
              ? (asRecord(values[1])?.drills as unknown[])
              : [];
        } else if (tab === "connectors") {
          next.connectors = asRecord(values[0]);
          next.outbox = Array.isArray(values[1]) ? (values[1] as unknown[]) : asRecord(values[1])?.outbox as unknown[] ?? null;
        }
        return next;
      });
    },
    [api, locale],
  );

  useEffect(() => {
    void loadTab(state.tab);
    // Only reload when the tab or actor changes; api is stable per props.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.tab, actor.actorId, api]);

  async function stage(task: () => Promise<AdminReceipt>): Promise<void> {
    setState((prev) => ({ ...prev, busy: true, error: null, sectionNote: null }));
    try {
      const staged = await task();
      setState((prev) => ({ ...prev, busy: false, staged }));
    } catch (err) {
      setState((prev) => ({ ...prev, busy: false, error: err }));
    }
  }

  return (
    <ConnectAdminView
      state={state}
      locale={locale}
      onTab={(tab) => setState((prev) => ({ ...prev, tab, staged: null, error: null }))}
      onRefresh={() => {
        void loadTab(state.tab);
      }}
      onRetention={(dataClass, days) => {
        void stage(() => api.post("/admin/retention-policy", { data_class: dataClass, retention_days: days }));
      }}
      onFeatureFlag={(flag, enabled) => {
        void stage(() => api.post("/admin/feature-flag", { flag, enabled }));
      }}
      onKillSwitch={(engaged, reason) => {
        void stage(() => api.post("/admin/kill-switch", { engaged, reason }));
      }}
    />
  );
}
