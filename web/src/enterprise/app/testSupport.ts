import type { EnterpriseHost, EnterpriseMeta, FetchLike } from "./api";

export interface RecordedRequest {
  url: string;
  method: string;
  headers: Record<string, string>;
  body?: string;
  credentials?: RequestCredentials;
}

export interface FetchReply {
  status: number;
  body: unknown;
}

export function response(status: number, payload: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
    headers: { get: () => null },
  } as unknown as Response;
}

export function makeFetch(
  handler: (req: RecordedRequest) => FetchReply | Promise<FetchReply>,
): { fetchImpl: FetchLike; calls: RecordedRequest[] } {
  const calls: RecordedRequest[] = [];
  const fetchImpl: FetchLike = async (input, init) => {
    const headers: Record<string, string> = {};
    const rawHeaders = init?.headers;
    if (rawHeaders && typeof rawHeaders === "object" && !Array.isArray(rawHeaders)) {
      for (const [key, value] of Object.entries(rawHeaders)) {
        if (typeof value === "string") headers[key] = value;
      }
    }
    const req: RecordedRequest = {
      url: input,
      method: init?.method ?? "GET",
      headers,
      ...(typeof init?.body === "string" ? { body: init.body } : {}),
      credentials: init?.credentials,
    };
    calls.push(req);
    const reply = await handler(req);
    return response(reply.status, reply.body);
  };
  return { fetchImpl, calls };
}

export function headerValue(req: RecordedRequest, name: string): string | undefined {
  const target = name.toLowerCase();
  for (const [key, value] of Object.entries(req.headers)) {
    if (key.toLowerCase() === target) return value;
  }
  return undefined;
}

export const TEST_HOST: EnterpriseHost = {
  host_embed: {
    enabled: false,
    frame_ancestors: [],
    csp_frame_ancestors: "frame-ancestors 'none'",
    x_frame_options: "DENY",
  },
  session: {
    cookie_name: "alan_session",
    cookie_http_only: true,
    cookie_same_site: "lax",
    cookie_secure: true,
    csrf_cookie_name: "alan_csrf",
    csrf_header: "X-CSRF-Token",
    session_ttl_seconds: 3600,
  },
  theme: { locale: "en", timezone: "Asia/Dubai" },
  launch_endpoint: "/api/enterprise/v1/auth/launch",
};

export const TEST_META: EnterpriseMeta = {
  api_version: "enterprise-v1",
  service: "alchemist",
  environment: "test",
  feature_flags: {
    "enterprise.today.v1": false,
    "enterprise.ask_work.v1": false,
    "enterprise.investigation_canvas.v1": false,
    "enterprise.skills.v1": false,
  },
};

export const TEST_ACTOR_FIELDS = {
  actor_id: "syn-actor-principal",
  actor_type: "user",
  group_id: "syn-group-001",
  school_id: "syn-school-001",
  roles: ["principal"],
  scopes: ["read:school"],
};
