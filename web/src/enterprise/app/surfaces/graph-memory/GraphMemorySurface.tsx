import { useEffect, useMemo, useState, type FormEvent, type ReactElement } from "react";

import { plainErrorMessage, type FetchLike } from "../../api";
import { direction, type Locale } from "../../i18n";
import type { SessionActor } from "../../session";
import "./graph-memory.css";

export const DEFAULT_GRAPH_MEMORY_BASE_URL = "/api/enterprise/v1";

export type GraphMemoryTab = "graph" | "memory" | "forget";
export const GRAPH_MEMORY_TABS: readonly GraphMemoryTab[] = ["graph", "memory", "forget"];

export interface GraphNode {
  node_id?: string;
  node_type?: string;
  label?: string;
  name?: string;
  domain?: string;
  valid_from?: string;
  valid_to?: string;
  source_ref?: string;
  acl?: unknown;
  [key: string]: unknown;
}

export interface GraphEdge {
  edge_id?: string;
  edge_type?: string;
  source?: string;
  target?: string;
  source_ref?: string;
  valid_from?: string;
  valid_to?: string;
  [key: string]: unknown;
}

export interface GraphResponse {
  status?: string;
  as_of?: string;
  generated_at?: string;
  nodes?: GraphNode[];
  edges?: GraphEdge[];
  filtered_count?: number;
  source_links?: string[];
  empty?: boolean;
  message?: string | null;
  [key: string]: unknown;
}

export interface MemoryEntry {
  memory_id?: string;
  entry_id?: string;
  store?: string;
  content?: string;
  text?: string;
  confidence?: number;
  provenance?: { source_ref?: string; [key: string]: unknown };
  effective_from?: string;
  effective_to?: string;
  conflict?: boolean;
  conflicts_with?: string[];
  [key: string]: unknown;
}

export interface MemorySearchResponse {
  status?: string;
  as_of?: string;
  entries?: MemoryEntry[];
  searched_count?: number;
  filtered_count?: number;
  acl_filtered_count?: number;
  source_links?: string[];
  empty?: boolean;
  message?: string | null;
  refusal?: { code?: string; message?: string; missing?: string[]; next_steps?: string[] };
  [key: string]: unknown;
}

export interface MemoryStore {
  store: string;
  description?: string;
  accessible_entry_count?: number;
  staff_profile_self_only?: boolean;
}

export interface MemorySummary {
  status?: string;
  as_of?: string;
  stores?: MemoryStore[];
  total_accessible_entries?: number;
  empty?: boolean;
  message?: string | null;
  [key: string]: unknown;
}

export interface ForgetReceipt {
  status?: string;
  subject_ref?: string;
  deleted?: boolean;
  receipt?: unknown;
  approval_id?: string;
  approval_status?: string;
  requires_dual_approval?: boolean;
  as_of?: string;
  message?: string | null;
  refusal?: { code?: string; message?: string };
  [key: string]: unknown;
}

export interface GraphMemorySurfaceProps {
  actor: SessionActor;
  locale: Locale;
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
}

interface Copy {
  eyebrow: string;
  title: string;
  tabs: Record<GraphMemoryTab, string>;
  loading: string;
  refresh: string;
  graphTitle: string;
  graphIntro: string;
  nodeType: string;
  domain: string;
  asOf: string;
  any: string;
  runGraph: string;
  nodes: string;
  edges: string;
  sourceLinks: string;
  filtered: string;
  graphEmpty: string;
  nodeSource: string;
  validFrom: string;
  validTo: string;
  memoryTitle: string;
  memoryIntro: string;
  fiveStores: string;
  totalEntries: string;
  selfOnly: string;
  searchLabel: string;
  searchPlaceholder: string;
  searchAction: string;
  memoryEmpty: string;
  confidence: string;
  provenance: string;
  effectiveFrom: string;
  effectiveTo: string;
  conflict: string;
  forgetTitle: string;
  forgetIntro: string;
  subjectRef: string;
  reason: string;
  forgetAction: string;
  stagedTitle: string;
  deletedNow: string;
  dualApproval: string;
  receiptStatus: string;
  approvalId: string;
  working: string;
  refusalTitle: string;
  errorTitle: string;
  aclTitle: string;
  aclBody: string;
}

const COPY: Record<"en" | "ar", Copy> = {
  en: {
    eyebrow: "Graph & memory",
    title: "What Alan knows",
    tabs: { graph: "Graph explorer", memory: "Memory stores", forget: "Forget / erasure" },
    loading: "Loading school graph and memory…",
    refresh: "Refresh",
    graphTitle: "Temporal school graph",
    graphIntro:
      "Every node and edge shows its source and validity window. Access is scoped to your role and school.",
    nodeType: "Node type",
    domain: "Domain",
    asOf: "As of date",
    any: "Any",
    runGraph: "Load graph view",
    nodes: "Nodes",
    edges: "Edges",
    sourceLinks: "Source links",
    filtered: "hidden by role, tenant or date filters",
    graphEmpty: "No graph records your role can access match this view.",
    nodeSource: "Source",
    validFrom: "Valid from",
    validTo: "Valid to",
    memoryTitle: "Memory stores",
    memoryIntro:
      "Alan remembers only permitted staff and organisational context. Student facts are never stored in memory.",
    fiveStores: "Five memory stores",
    totalEntries: "accessible entries",
    selfOnly: "Visible only to the staff member who owns it",
    searchLabel: "Search memory",
    searchPlaceholder: "Search permitted memory, e.g. attendance escalation procedure",
    searchAction: "Search memory",
    memoryEmpty: "No memories your role can access matched that search.",
    confidence: "Confidence",
    provenance: "Provenance",
    effectiveFrom: "Effective from",
    effectiveTo: "Effective to",
    conflict: "Conflict flagged",
    forgetTitle: "Request memory erasure",
    forgetIntro:
      "Forget requests are staged for named human approval. Nothing is deleted immediately, and student references are refused because student facts are not memorised.",
    subjectRef: "Subject reference (not a student)",
    reason: "Reason",
    forgetAction: "Stage erasure request",
    stagedTitle: "Erasure request staged",
    deletedNow: "Deleted immediately",
    dualApproval: "Requires two named approvers",
    receiptStatus: "Receipt status",
    approvalId: "Approval ID",
    working: "Working…",
    refusalTitle: "That action is blocked for now",
    errorTitle: "That could not be completed",
    aclTitle: "Your role cannot view this",
    aclBody:
      "Ask a school administrator if your role needs access. Cross-school graph and memory records are never shown.",
  },
  ar: {
    eyebrow: "الرسم المعرفي والذاكرة",
    title: "ما يعرفه آلان",
    tabs: { graph: "مستكشف الرسم", memory: "مخازن الذاكرة", forget: "النسيان / المحو" },
    loading: "جارٍ تحميل رسم المدرسة والذاكرة…",
    refresh: "تحديث",
    graphTitle: "الرسم الزمني للمدرسة",
    graphIntro:
      "كل عقدة وعلاقة تعرض مصدرها وفترة صلاحيتها. الوصول مقيد بدورك ومدرستك.",
    nodeType: "نوع العقدة",
    domain: "المجال",
    asOf: "تاريخ الاعتبار",
    any: "أي",
    runGraph: "تحميل عرض الرسم",
    nodes: "العقد",
    edges: "العلاقات",
    sourceLinks: "روابط المصدر",
    filtered: "مخفية حسب الدور أو المدرسة أو التاريخ",
    graphEmpty: "لا توجد سجلات رسم يمكن لدورك الوصول إليها في هذا العرض.",
    nodeSource: "المصدر",
    validFrom: "صالح من",
    validTo: "صالح حتى",
    memoryTitle: "مخازن الذاكرة",
    memoryIntro:
      "يتذكر آلان فقط السياق المسموح للموظفين والمؤسسة. لا تُخزّن حقائق الطلاب في الذاكرة أبداً.",
    fiveStores: "خمسة مخازن للذاكرة",
    totalEntries: "مدخلات متاحة",
    selfOnly: "مرئي فقط للموظف المالك",
    searchLabel: "البحث في الذاكرة",
    searchPlaceholder: "ابحث في الذاكرة المسموحة",
    searchAction: "بحث في الذاكرة",
    memoryEmpty: "لم تطابق أي ذكريات متاحة لدورك هذا البحث.",
    confidence: "الثقة",
    provenance: "المصدر",
    effectiveFrom: "ساري من",
    effectiveTo: "ساري حتى",
    conflict: "تعارض محدد",
    forgetTitle: "طلب محو الذاكرة",
    forgetIntro:
      "تُحفظ طلبات النسيان لموافقة بشرية معتمدة. لا يُحذف شيء فوراً، وتُرفض مراجع الطلاب لأن حقائق الطلاب لا تُحفظ في الذاكرة.",
    subjectRef: "مرجع الموضوع (ليس طالباً)",
    reason: "السبب",
    forgetAction: "حفظ طلب المحو للموافقة",
    stagedTitle: "تم حفظ طلب المحو",
    deletedNow: "حُذف فوراً",
    dualApproval: "يتطلب موافقين معتمدين اثنين",
    receiptStatus: "حالة الإيصال",
    approvalId: "رقم الموافقة",
    working: "جارٍ العمل…",
    refusalTitle: "هذا الإجراء محجوب حالياً",
    errorTitle: "تعذر إكمال ذلك",
    aclTitle: "دورك لا يسمح بعرض هذا",
    aclBody:
      "اسأل مسؤول المدرسة إذا كان دورك يحتاج إلى وصول. لا تُعرض سجلات الرسم أو الذاكرة من مدارس أخرى أبداً.",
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

export class GraphMemoryApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly refusal: boolean;

  constructor(code: string, status: number, refusal: boolean) {
    super(code);
    this.name = "GraphMemoryApiError";
    this.code = code;
    this.status = status;
    this.refusal = refusal;
  }
}

export function graphMemoryErrorText(error: unknown, locale: Locale): string {
  const c = copy(locale);
  const code = error instanceof GraphMemoryApiError ? error.code : "UNKNOWN_ERROR";
  const known: Record<string, { en: string; ar: string }> = {
    ACL_DENIED: { en: `${c.aclTitle}. ${c.aclBody}`, ar: `${c.aclTitle}. ${c.aclBody}` },
    FORBIDDEN: { en: `${c.aclTitle}. ${c.aclBody}`, ar: `${c.aclTitle}. ${c.aclBody}` },
    TENANT_DENIED: {
      en: "That record belongs to a different school or group than your session.",
      ar: "هذا السجل يخص مدرسة أو مجموعة مختلفة عن جلستك.",
    },
    GATE_BLOCKED: {
      en: "Direct deletion is blocked. Submit a forget request so named humans can approve it; nothing was deleted.",
      ar: "الحذف المباشر محجوب. أرسل طلب نسيان ليوافق عليه أشخاص معتمدون؛ لم يُحذف شيء.",
    },
    INVALID_REQUEST: {
      en: "The request could not be understood. Check the fields and try again.",
      ar: "تعذر فهم الطلب. تحقق من الحقول وحاول مرة أخرى.",
    },
    NO_EVIDENCE: {
      en: "No permitted evidence matches that view yet.",
      ar: "لا توجد أدلة مسموحة تطابق هذا العرض بعد.",
    },
    AUTH_REQUIRED: { en: "Sign in to continue.", ar: "يرجى تسجيل الدخول للمتابعة." },
    NOT_CONFIGURED: {
      en: "This workspace is not connected to the school graph yet. Ask an administrator to finish setup.",
      ar: "مساحة العمل هذه غير متصلة برسم المدرسة بعد. اطلب من المسؤول إكمال الإعداد.",
    },
  };
  const entry = known[code];
  if (entry) return locale === "ar" ? entry.ar : entry.en;
  return plainErrorMessage(code, locale, null) || c.errorTitle;
}

function errorFromResponse(payload: unknown, status: number): GraphMemoryApiError {
  const root = asRecord(payload);
  const detail = asRecord(root?.detail);
  const source = detail ?? root ?? {};
  const raw = source.code ?? root?.code;
  const code =
    typeof raw === "string" && raw.trim()
      ? raw.trim().toUpperCase()
      : status === 401
        ? "AUTH_REQUIRED"
        : status === 403
          ? "FORBIDDEN"
          : "UNKNOWN_ERROR";
  const refusal = status === 403 || status === 422 || status === 409 || /REFUS|GATE|ACL|TENANT|NO_EVIDENCE/.test(code);
  return new GraphMemoryApiError(code, status, refusal);
}

export interface GraphMemoryApi {
  queryGraph(filter: {
    node_type?: string;
    domain?: string;
    as_of?: string;
  }): Promise<GraphResponse>;
  searchMemory(query: string, stores?: string[]): Promise<MemorySearchResponse>;
  memorySummary(): Promise<MemorySummary>;
  forgetMemory(subjectRef: string, reason: string): Promise<ForgetReceipt>;
}

export function createGraphMemoryApi(options: {
  fetchImpl?: FetchLike;
  baseUrl?: string;
  readCsrf?: () => string | null;
} = {}): GraphMemoryApi {
  const base = (options.baseUrl ?? DEFAULT_GRAPH_MEMORY_BASE_URL).replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? defaultFetch;
  const readCsrf = options.readCsrf ?? (() => defaultReadCookie("alan_csrf"));

  async function request<T>(path: string, method: "GET" | "POST", body?: unknown): Promise<T> {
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
      throw new GraphMemoryApiError("NETWORK_ERROR", 0, false);
    }
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) throw errorFromResponse(payload, response.status);
    if (payload === null) throw new GraphMemoryApiError("INVALID_RESPONSE", response.status, false);
    return payload as T;
  }

  return {
    queryGraph(filter) {
      const params = new URLSearchParams();
      if (filter.node_type?.trim()) params.set("node_type", filter.node_type.trim());
      if (filter.domain?.trim()) params.set("domain", filter.domain.trim());
      if (filter.as_of?.trim()) params.set("as_of", filter.as_of.trim());
      const suffix = params.toString() ? `?${params.toString()}` : "";
      return request<GraphResponse>(`/graph/query${suffix}`, "GET");
    },
    searchMemory(query, stores) {
      const body: Record<string, unknown> = { query };
      if (stores && stores.length > 0) body.stores = stores;
      return request<MemorySearchResponse>("/memory/search", "POST", body);
    },
    async memorySummary() {
      const payload = await request<MemorySummary>("/memory/summary", "GET");
      return payload;
    },
    forgetMemory(subjectRef, reason) {
      return request<ForgetReceipt>("/memory/forget", "POST", {
        subject_ref: subjectRef,
        reason: reason || "right_to_erasure",
      });
    },
  };
}

export interface GraphMemoryViewState {
  tab: GraphMemoryTab;
  loading: boolean;
  busy: boolean;
  error: unknown;
  graph: GraphResponse | null;
  memorySummary: MemorySummary | null;
  searchResult: MemorySearchResponse | null;
  forgetReceipt: ForgetReceipt | null;
  notice: string | null;
}

function ErrorAlert({ error, locale }: { error: unknown; locale: Locale }): ReactElement {
  const c = copy(locale);
  const refusal = error instanceof GraphMemoryApiError && error.refusal;
  const code = error instanceof GraphMemoryApiError ? error.code : undefined;
  return (
    <div
      className={refusal ? "alan-gm-alert alan-gm-refusal" : "alan-gm-alert"}
      role="alert"
      data-refusal-code={code}
    >
      <strong>{refusal ? c.refusalTitle : c.errorTitle}</strong>
      <p>{graphMemoryErrorText(error, locale)}</p>
    </div>
  );
}

export function GraphPanel({
  graph,
  locale,
  busy,
  onQuery,
}: {
  graph: GraphResponse | null;
  locale: Locale;
  busy: boolean;
  onQuery: (filter: { node_type: string; domain: string; as_of: string }) => void;
}): ReactElement {
  const c = copy(locale);
  const [nodeType, setNodeType] = useState("");
  const [domain, setDomain] = useState("");
  const [asOf, setAsOf] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onQuery({ node_type: nodeType, domain, as_of: asOf });
  }

  const nodes = graph?.nodes ?? [];
  const edges = graph?.edges ?? [];
  const sourceLinks = graph?.source_links ?? [];

  return (
    <div className="alan-gm-panel" role="tabpanel" aria-label={c.tabs.graph}>
      <h2>{c.graphTitle}</h2>
      <p className="alan-gm-intro">{c.graphIntro}</p>
      <form className="alan-gm-form" onSubmit={handleSubmit}>
        <label className="alan-gm-field">
          <span>{c.nodeType}</span>
          <input value={nodeType} onChange={(event) => setNodeType(event.target.value)} maxLength={80} />
        </label>
        <label className="alan-gm-field">
          <span>{c.domain}</span>
          <input value={domain} onChange={(event) => setDomain(event.target.value)} maxLength={80} />
        </label>
        <label className="alan-gm-field">
          <span>{c.asOf}</span>
          <input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} />
        </label>
        <button type="submit" className="alan-gm-button" disabled={busy}>
          {busy ? c.working : c.runGraph}
        </button>
      </form>
      {graph ? (
        <>
          <p className="alan-gm-meta">
            {c.asOf}: {graph.as_of ?? "—"} · {Number(graph.filtered_count ?? 0)} {c.filtered}
          </p>
          {nodes.length === 0 && edges.length === 0 ? (
            <p className="alan-gm-empty">{graph.message ?? c.graphEmpty}</p>
          ) : (
            <div className="alan-gm-grid">
              <section aria-label={c.nodes}>
                <h3>
                  {c.nodes} ({nodes.length})
                </h3>
                <ul className="alan-gm-list">
                  {nodes.map((node, index) => (
                    <li key={node.node_id ?? index} className="alan-gm-card" data-node-id={node.node_id}>
                      <strong>{node.label ?? node.name ?? node.node_id ?? c.any}</strong>
                      <span className="alan-gm-chip">{node.node_type ?? c.any}</span>
                      {node.domain ? <span className="alan-gm-chip">{node.domain}</span> : null}
                      <dl className="alan-gm-facts">
                        {node.source_ref ? (
                          <>
                            <dt>{c.nodeSource}</dt>
                            <dd>{node.source_ref}</dd>
                          </>
                        ) : null}
                        {node.valid_from ? (
                          <>
                            <dt>{c.validFrom}</dt>
                            <dd>{node.valid_from}</dd>
                          </>
                        ) : null}
                        {node.valid_to ? (
                          <>
                            <dt>{c.validTo}</dt>
                            <dd>{node.valid_to}</dd>
                          </>
                        ) : null}
                      </dl>
                    </li>
                  ))}
                </ul>
              </section>
              <section aria-label={c.edges}>
                <h3>
                  {c.edges} ({edges.length})
                </h3>
                <ul className="alan-gm-list">
                  {edges.map((edge, index) => (
                    <li key={edge.edge_id ?? index} className="alan-gm-card" data-edge-id={edge.edge_id}>
                      <strong>
                        {edge.source ?? "?"} → {edge.target ?? "?"}
                      </strong>
                      <span className="alan-gm-chip">{edge.edge_type ?? c.any}</span>
                      {edge.source_ref ? (
                        <p className="alan-gm-meta">
                          {c.nodeSource}: {edge.source_ref}
                        </p>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </section>
            </div>
          )}
          {sourceLinks.length > 0 ? (
            <section className="alan-gm-sources" aria-label={c.sourceLinks}>
              <h3>{c.sourceLinks}</h3>
              <ul>
                {sourceLinks.map((link) => (
                  <li key={link}>{link}</li>
                ))}
              </ul>
            </section>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

export function MemoryPanel({
  summary,
  result,
  locale,
  busy,
  onSearch,
}: {
  summary: MemorySummary | null;
  result: MemorySearchResponse | null;
  locale: Locale;
  busy: boolean;
  onSearch: (query: string) => void;
}): ReactElement {
  const c = copy(locale);
  const [query, setQuery] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!query.trim()) return;
    onSearch(query.trim());
  }

  const stores = summary?.stores ?? [];
  const entries = result?.entries ?? [];

  return (
    <div className="alan-gm-panel" role="tabpanel" aria-label={c.tabs.memory}>
      <h2>{c.memoryTitle}</h2>
      <p className="alan-gm-intro">{c.memoryIntro}</p>
      <section className="alan-gm-stores" aria-label={c.fiveStores}>
        <h3>
          {c.fiveStores} · {Number(summary?.total_accessible_entries ?? 0)} {c.totalEntries}
        </h3>
        <ul className="alan-gm-store-list">
          {stores.map((store) => (
            <li key={store.store} className="alan-gm-card" data-store={store.store}>
              <strong>{store.store}</strong>
              <p>{store.description ?? ""}</p>
              <span className="alan-gm-chip">
                {Number(store.accessible_entry_count ?? 0)} {c.totalEntries}
              </span>
              {store.staff_profile_self_only ? (
                <span className="alan-gm-chip alan-gm-chip-warn">{c.selfOnly}</span>
              ) : null}
            </li>
          ))}
        </ul>
      </section>
      <form className="alan-gm-form" onSubmit={handleSubmit}>
        <label className="alan-gm-field alan-gm-field-wide">
          <span>{c.searchLabel}</span>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={c.searchPlaceholder}
            maxLength={300}
          />
        </label>
        <button type="submit" className="alan-gm-button" disabled={busy || !query.trim()}>
          {busy ? c.working : c.searchAction}
        </button>
      </form>
      {result ? (
        <section aria-label={c.searchLabel}>
          <p className="alan-gm-meta">
            {Number(result.searched_count ?? 0)} searched · {Number(result.acl_filtered_count ?? 0)} hidden by
            permission
          </p>
          {entries.length === 0 ? (
            <p className="alan-gm-empty">{result.message ?? c.memoryEmpty}</p>
          ) : (
            <ul className="alan-gm-list">
              {entries.map((entry, index) => (
                <li
                  key={entry.memory_id ?? entry.entry_id ?? index}
                  className="alan-gm-card"
                  data-store={entry.store}
                >
                  <strong>{entry.content ?? entry.text ?? c.any}</strong>
                  <span className="alan-gm-chip">{entry.store ?? c.any}</span>
                  {entry.conflict ? (
                    <span className="alan-gm-chip alan-gm-chip-warn">{c.conflict}</span>
                  ) : null}
                  <dl className="alan-gm-facts">
                    {typeof entry.confidence === "number" ? (
                      <>
                        <dt>{c.confidence}</dt>
                        <dd>{entry.confidence}</dd>
                      </>
                    ) : null}
                    {entry.provenance?.source_ref ? (
                      <>
                        <dt>{c.provenance}</dt>
                        <dd>{entry.provenance.source_ref}</dd>
                      </>
                    ) : null}
                    {entry.effective_from ? (
                      <>
                        <dt>{c.effectiveFrom}</dt>
                        <dd>{entry.effective_from}</dd>
                      </>
                    ) : null}
                    {entry.effective_to ? (
                      <>
                        <dt>{c.effectiveTo}</dt>
                        <dd>{entry.effective_to}</dd>
                      </>
                    ) : null}
                  </dl>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
    </div>
  );
}

export function ForgetPanel({
  receipt,
  locale,
  busy,
  onForget,
}: {
  receipt: ForgetReceipt | null;
  locale: Locale;
  busy: boolean;
  onForget: (subjectRef: string, reason: string) => void;
}): ReactElement {
  const c = copy(locale);
  const [subjectRef, setSubjectRef] = useState("");
  const [reason, setReason] = useState("right_to_erasure");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!subjectRef.trim()) return;
    onForget(subjectRef.trim(), reason.trim());
  }

  return (
    <div className="alan-gm-panel" role="tabpanel" aria-label={c.tabs.forget}>
      <h2>{c.forgetTitle}</h2>
      <p className="alan-gm-intro">{c.forgetIntro}</p>
      <form className="alan-gm-form" onSubmit={handleSubmit}>
        <label className="alan-gm-field alan-gm-field-wide">
          <span>{c.subjectRef}</span>
          <input
            value={subjectRef}
            onChange={(event) => setSubjectRef(event.target.value)}
            maxLength={200}
          />
        </label>
        <label className="alan-gm-field alan-gm-field-wide">
          <span>{c.reason}</span>
          <input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={300} />
        </label>
        <button type="submit" className="alan-gm-button" disabled={busy || !subjectRef.trim()}>
          {busy ? c.working : c.forgetAction}
        </button>
      </form>
      {receipt ? (
        <section className="alan-gm-receipt" aria-label={c.stagedTitle} role="status">
          <h3>{c.stagedTitle}</h3>
          <p>{receipt.message ?? ""}</p>
          <dl className="alan-gm-facts">
            <dt>{c.deletedNow}</dt>
            <dd>{receipt.deleted === true ? "yes" : "no"}</dd>
            <dt>{c.dualApproval}</dt>
            <dd>{receipt.requires_dual_approval ? "yes" : "no"}</dd>
            <dt>{c.approvalId}</dt>
            <dd>{receipt.approval_id ?? "—"}</dd>
            <dt>{c.receiptStatus}</dt>
            <dd>{receipt.approval_status ?? receipt.status ?? "—"}</dd>
          </dl>
        </section>
      ) : null}
    </div>
  );
}

export function GraphMemoryView({
  state,
  locale,
  onTab,
  onRefresh,
  onGraphQuery,
  onMemorySearch,
  onForget,
}: {
  state: GraphMemoryViewState;
  locale: Locale;
  onTab: (tab: GraphMemoryTab) => void;
  onRefresh: () => void;
  onGraphQuery: (filter: { node_type: string; domain: string; as_of: string }) => void;
  onMemorySearch: (query: string) => void;
  onForget: (subjectRef: string, reason: string) => void;
}): ReactElement {
  const c = copy(locale);
  const aclBlocked =
    state.error instanceof GraphMemoryApiError &&
    (state.error.code === "FORBIDDEN" || state.error.code === "ACL_DENIED");

  return (
    <section className="alan-gm" lang={locale} dir={direction(locale)} aria-labelledby="alan-gm-title">
      <header className="alan-gm-header">
        <div>
          <p className="alan-gm-eyebrow">{c.eyebrow}</p>
          <h1 id="alan-gm-title">{c.title}</h1>
        </div>
        <button type="button" className="alan-gm-button alan-gm-button-quiet" onClick={onRefresh}>
          {c.refresh}
        </button>
      </header>
      <div className="alan-gm-tabs" role="tablist" aria-label={c.title}>
        {GRAPH_MEMORY_TABS.map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={state.tab === tab}
            className={state.tab === tab ? "alan-gm-tab alan-gm-tab-active" : "alan-gm-tab"}
            onClick={() => onTab(tab)}
          >
            {c.tabs[tab]}
          </button>
        ))}
      </div>
      {state.notice ? (
        <p className="alan-gm-notice" role="status" aria-live="polite">
          {state.notice}
        </p>
      ) : null}
      {state.error ? <ErrorAlert error={state.error} locale={locale} /> : null}
      {state.loading ? (
        <p className="alan-gm-state" role="status" aria-busy="true">
          {c.loading}
        </p>
      ) : null}
      {!state.loading && aclBlocked ? (
        <section className="alan-gm-acl" data-acl-denied="true">
          <h2>{c.aclTitle}</h2>
          <p>{c.aclBody}</p>
        </section>
      ) : null}
      {!state.loading && !aclBlocked && state.tab === "graph" ? (
        <GraphPanel graph={state.graph} locale={locale} busy={state.busy} onQuery={onGraphQuery} />
      ) : null}
      {!state.loading && !aclBlocked && state.tab === "memory" ? (
        <MemoryPanel
          summary={state.memorySummary}
          result={state.searchResult}
          locale={locale}
          busy={state.busy}
          onSearch={onMemorySearch}
        />
      ) : null}
      {!state.loading && !aclBlocked && state.tab === "forget" ? (
        <ForgetPanel receipt={state.forgetReceipt} locale={locale} busy={state.busy} onForget={onForget} />
      ) : null}
    </section>
  );
}

export function GraphMemorySurface({
  actor,
  locale,
  fetchImpl,
  baseUrl,
  readCsrf,
}: GraphMemorySurfaceProps): ReactElement {
  const api = useMemo(
    () => createGraphMemoryApi({ fetchImpl, baseUrl, readCsrf }),
    [fetchImpl, baseUrl, readCsrf],
  );
  const [state, setState] = useState<GraphMemoryViewState>({
    tab: "graph",
    loading: true,
    busy: false,
    error: null,
    graph: null,
    memorySummary: null,
    searchResult: null,
    forgetReceipt: null,
    notice: null,
  });

  const refresh = useMemo(
    () => async () => {
      setState((prev) => ({ ...prev, loading: true, error: null, notice: null }));
      try {
        const [graph, memorySummary] = await Promise.all([api.queryGraph({}), api.memorySummary()]);
        setState((prev) => ({ ...prev, loading: false, graph, memorySummary }));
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
    <GraphMemoryView
      state={state}
      locale={locale}
      onTab={(tab) => setState((prev) => ({ ...prev, tab, error: null, notice: null }))}
      onRefresh={() => {
        void refresh();
      }}
      onGraphQuery={(filter) => {
        void runBusy(async () => {
          const graph = await api.queryGraph(filter);
          setState((prev) => ({ ...prev, graph }));
        });
      }}
      onMemorySearch={(query) => {
        void runBusy(async () => {
          const searchResult = await api.searchMemory(query);
          setState((prev) => ({ ...prev, searchResult }));
        });
      }}
      onForget={(subjectRef, reason) => {
        void runBusy(async () => {
          const forgetReceipt = await api.forgetMemory(subjectRef, reason);
          setState((prev) => ({
            ...prev,
            forgetReceipt,
            notice: forgetReceipt.message ?? copy(locale).stagedTitle,
          }));
        });
      }}
    />
  );
}
