import { afterEach, describe, expect, it, vi } from "vitest";

import { refusalHeadline } from "../i18n/i18n";
import {
  EnterpriseApi,
  plainErrorMessage,
  type EnterpriseHost,
  type EnterpriseMeta,
} from "./api";
import {
  HOST_LAUNCH_MESSAGE_TYPE,
  attachHostMessageListener,
  createSessionStore,
  isAllowedHostOrigin,
  type SessionState,
} from "./session";
import {
  TEST_ACTOR_FIELDS,
  TEST_HOST,
  TEST_META,
  headerValue,
  makeFetch,
  type FetchReply,
  type RecordedRequest,
} from "./testSupport";

const CSRF_FAKE = "synthetic-csrf-value-session-001";
const ASSERTION_FAKE = "synthetic-host-assertion-001";

afterEach(() => {
  vi.restoreAllMocks();
});

function metaWith(flags: Record<string, boolean>): EnterpriseMeta {
  return {
    ...TEST_META,
    feature_flags: { ...TEST_META.feature_flags, ...flags },
  };
}

function hostWith(
  overrides: Omit<Partial<EnterpriseHost>, "session"> & {
    session?: Partial<EnterpriseHost["session"]>;
  } = {},
): EnterpriseHost {
  return {
    ...TEST_HOST,
    ...overrides,
    session: { ...TEST_HOST.session, ...(overrides.session ?? {}) },
  };
}

function whoamiPayload(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    actor: TEST_ACTOR_FIELDS,
    auth_method: "cookie",
    expires_at: "2099-01-01T00:00:00Z",
    ...overrides,
  };
}

interface ControllerOptions {
  meta?: EnterpriseMeta;
  host?: EnterpriseHost;
  whoami?: FetchReply;
  readCookie?: (name: string) => string | null;
  now?: () => number;
  handler?: (req: RecordedRequest) => FetchReply | undefined;
}

function makeController(options: ControllerOptions = {}): {
  store: ReturnType<typeof createSessionStore>;
  calls: RecordedRequest[];
} {
  const { fetchImpl, calls } = makeFetch((req) => {
    const override = options.handler?.(req);
    if (override) return override;
    if (req.method === "GET" && req.url.endsWith("/meta")) {
      return { status: 200, body: options.meta ?? TEST_META };
    }
    if (req.method === "GET" && req.url.endsWith("/host")) {
      return { status: 200, body: options.host ?? TEST_HOST };
    }
    if (req.method === "GET" && req.url.endsWith("/auth/whoami")) {
      return options.whoami ?? { status: 200, body: whoamiPayload() };
    }
    return { status: 404, body: { status: "error", code: "NOT_FOUND", message: "NOT_FOUND" } };
  });
  const api = new EnterpriseApi({
    fetchImpl,
    timeoutMs: 1000,
    ...(options.readCookie ? { readCookie: options.readCookie } : {}),
  });
  const store = createSessionStore({
    api,
    initialLocale: "en",
    now: options.now ?? (() => Date.parse("2026-12-18T10:00:00Z")),
  });
  return { store, calls };
}

async function withBlockedStorage<T>(fn: () => Promise<T>): Promise<T> {
  const keys = ["localStorage", "sessionStorage"] as const;
  const saved = keys.map((key) => Object.getOwnPropertyDescriptor(globalThis, key));
  for (const key of keys) {
    Object.defineProperty(globalThis, key, {
      configurable: true,
      get() {
        throw new Error(`${key} must not be accessed`);
      },
    });
  }
  try {
    return await fn();
  } finally {
    keys.forEach((key, index) => {
      const descriptor = saved[index];
      if (descriptor) {
        Object.defineProperty(globalThis, key, descriptor);
      } else {
        delete (globalThis as unknown as Record<string, unknown>)[key];
      }
    });
  }
}

describe("enterprise app session state machine", () => {
  it("bootstraps meta, host and authenticated whoami", async () => {
    const host = hostWith({
      theme: { locale: "ar", timezone: "Asia/Dubai" },
      session: { csrf_cookie_name: "alan_csrf", csrf_header: "X-CSRF-Token" },
    });
    const meta = metaWith({ "enterprise.today.v1": true });
    const { store, calls } = makeController({
      meta,
      host,
      readCookie: (name) => (name === "alan_csrf" ? CSRF_FAKE : null),
    });

    expect(store.getState().phase).toBe("booting");
    const state = await store.bootstrap();

    expect(state.phase).toBe("authenticated");
    expect(state.actor).toEqual({
      actorId: "syn-actor-principal",
      actorType: "user",
      groupId: "syn-group-001",
      schoolId: "syn-school-001",
      roles: ["principal"],
      scopes: ["read:school"],
    });
    expect(state.authMethod).toBe("cookie");
    expect(state.expiresAt).toBe("2099-01-01T00:00:00Z");
    expect(state.flags["enterprise.today.v1"]).toBe(true);
    expect(state.flags["enterprise.ask_work.v1"]).toBe(false);
    expect(state.locale).toBe("ar");
    expect(state.direction).toBe("rtl");
    expect(state.timezone).toBe("Asia/Dubai");
    expect(state.errorCode).toBeNull();
    expect(state.notice).toBeNull();

    expect(calls).toHaveLength(3);
    expect(calls[0].url).toBe("/api/enterprise/v1/meta");
    expect(calls[1].url).toBe("/api/enterprise/v1/host");
    expect(calls[2].url).toBe("/api/enterprise/v1/auth/whoami");
    for (const call of calls) {
      expect(call.credentials).toBe("include");
      expect(call.url).not.toContain(CSRF_FAKE);
    }
    expect(JSON.stringify(state)).not.toContain(CSRF_FAKE);
    expect(JSON.stringify(state)).not.toContain("alan_session=");
  });

  it("handles an anonymous session from AUTH_REQUIRED without storing an error", async () => {
    const { store } = makeController({
      whoami: {
        status: 401,
        body: {
          status: "error",
          code: "AUTH_REQUIRED",
          message: "AUTH_REQUIRED",
          request_id: "req-synthetic-anon",
        },
      },
    });

    const state = await store.bootstrap();

    expect(state.phase).toBe("anonymous");
    expect(state.actor).toBeNull();
    expect(state.errorCode).toBeNull();
    expect(state.notice).toBeNull();
    expect(state.flags["enterprise.today.v1"]).toBe(false);
    expect(state.locale).toBe("en");
    expect(state.direction).toBe("ltr");
    expect(JSON.stringify(state)).not.toContain("AUTH_REQUIRED");
  });

  it("handles expired sessions from the backend and from the expiry clock", async () => {
    const expired = makeController({
      whoami: {
        status: 401,
        body: {
          status: "error",
          code: "SESSION_EXPIRED",
          message: "SESSION_EXPIRED",
          request_id: "req-synthetic-expired",
        },
      },
    });
    const expiredState = await expired.store.bootstrap();
    expect(expiredState.phase).toBe("expired");
    expect(expiredState.actor).toBeNull();
    expect(expiredState.errorCode).toBeNull();

    let nowMs = Date.parse("2026-12-18T10:00:00Z");
    const clocked = makeController({
      now: () => nowMs,
      whoami: {
        status: 200,
        body: whoamiPayload({ expires_at: "2026-12-18T10:05:00Z" }),
      },
    });
    const boot = await clocked.store.bootstrap();
    expect(boot.phase).toBe("authenticated");
    expect(boot.expiresAt).toBe("2026-12-18T10:05:00Z");

    nowMs = Date.parse("2026-12-18T10:06:00Z");
    expect(clocked.store.checkExpiry()).toBe(true);
    expect(clocked.store.getState().phase).toBe("expired");
    expect(clocked.store.getState().actor).toBeNull();
    expect(clocked.store.checkExpiry()).toBe(false);
  });

  it("normalizes errors and refusals to plain language", async () => {
    const blocked = makeController({
      whoami: {
        status: 500,
        body: {
          status: "error",
          code: "GATE_BLOCKED",
          message: "GATE_BLOCKED",
          request_id: "req-synthetic-gate",
        },
      },
    });
    const blockedState = await blocked.store.bootstrap();
    expect(blockedState.phase).toBe("error");
    expect(blockedState.errorCode).toBe("GATE_BLOCKED");
    const blockedText = plainErrorMessage(blockedState.errorCode ?? "", "en");
    expect(blockedText).toBe(refusalHeadline("GATE_BLOCKED", "en"));
    expect(blockedText).not.toContain("GATE_BLOCKED");

    const denied = makeController({
      whoami: {
        status: 403,
        body: {
          status: "error",
          code: "ACL_DENIED",
          message: "ACL_DENIED",
          request_id: "req-synthetic-acl",
        },
      },
    });
    const deniedState = await denied.store.bootstrap();
    expect(deniedState.phase).toBe("error");
    expect(deniedState.errorCode).toBe("ACL_DENIED");
    expect(plainErrorMessage(deniedState.errorCode ?? "", "en")).toBe(
      refusalHeadline("ACL_DENIED", "en"),
    );
    expect(plainErrorMessage(deniedState.errorCode ?? "", "ar")).toBe(
      refusalHeadline("ACL_DENIED", "ar"),
    );
    expect(plainErrorMessage(deniedState.errorCode ?? "", "ar")).not.toContain(
      "ACL_DENIED",
    );

    const { fetchImpl } = makeFetch(() => {
      throw new Error("offline");
    });
    const offlineApi = new EnterpriseApi({ fetchImpl, timeoutMs: 1000 });
    const offlineStore = createSessionStore({ api: offlineApi });
    const offlineState = await offlineStore.bootstrap();
    expect(offlineState.phase).toBe("error");
    expect(offlineState.errorCode).toBe("NETWORK_ERROR");
    expect(plainErrorMessage(offlineState.errorCode ?? "", "en")).not.toBe(
      "NETWORK_ERROR",
    );
  });

  it("sends CSRF headers on verify/revoke without tokens in URL, storage or logs", async () => {
    const logSpy = vi.spyOn(console, "log").mockImplementation(() => {});
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const infoSpy = vi.spyOn(console, "info").mockImplementation(() => {});

    await withBlockedStorage(async () => {
      const { store, calls } = makeController({
        readCookie: (name) => (name === "alan_csrf" ? CSRF_FAKE : null),
        handler: (req) => {
          if (req.method === "POST" && req.url.endsWith("/auth/verify")) {
            return {
              status: 200,
              body: {
                ok: true,
                status: "verified",
                auth_method: "cookie",
                actor: TEST_ACTOR_FIELDS,
                expires_at: "2099-01-01T00:00:00Z",
              },
            };
          }
          if (req.method === "POST" && req.url.endsWith("/auth/revoke")) {
            return { status: 200, body: { status: "revoked", actor_id: "syn-actor-principal" } };
          }
          return undefined;
        },
      });

      const booted = await store.bootstrap();
      expect(booted.phase).toBe("authenticated");

      const verifiedOk = await store.verify();
      expect(verifiedOk).toBe(true);
      const verifiedState = store.getState();
      expect(verifiedState.phase).toBe("authenticated");
      expect(verifiedState.notice).toBe("session_verified");
      expect(verifiedState.errorCode).toBeNull();

      const verifyCall = calls.filter((call) => call.url.endsWith("/auth/verify")).at(-1);
      expect(verifyCall?.method).toBe("POST");
      expect(verifyCall ? headerValue(verifyCall, "X-CSRF-Token") : undefined).toBe(
        CSRF_FAKE,
      );

      const revokedOk = await store.revoke();
      expect(revokedOk).toBe(true);
      const revokedState = store.getState();
      expect(revokedState.phase).toBe("anonymous");
      expect(revokedState.actor).toBeNull();
      expect(revokedState.notice).toBe("signed_out");
      expect(revokedState.errorCode).toBeNull();

      const revokeCall = calls.filter((call) => call.url.endsWith("/auth/revoke")).at(-1);
      expect(revokeCall?.method).toBe("POST");
      expect(revokeCall ? headerValue(revokeCall, "X-CSRF-Token") : undefined).toBe(
        CSRF_FAKE,
      );

      for (const call of calls) {
        expect(call.url).not.toContain(CSRF_FAKE);
      }
      expect(JSON.stringify(revokedState)).not.toContain(CSRF_FAKE);
    });

    expect(logSpy).not.toHaveBeenCalled();
    expect(warnSpy).not.toHaveBeenCalled();
    expect(errorSpy).not.toHaveBeenCalled();
    expect(infoSpy).not.toHaveBeenCalled();
  });

  it("accepts host postMessage launch only from allowed origins and keeps the assertion out of state", async () => {
    const logSpy = vi.spyOn(console, "log").mockImplementation(() => {});
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const host = hostWith({
      host_embed: {
        enabled: true,
        frame_ancestors: ["https://sis.school.example"],
        csp_frame_ancestors: "frame-ancestors https://sis.school.example",
        x_frame_options: "ALLOW-FROM https://sis.school.example",
      },
    });
    const { store, calls } = makeController({
      host,
      whoami: {
        status: 401,
        body: { status: "error", code: "AUTH_REQUIRED", message: "AUTH_REQUIRED" },
      },
      handler: (req) => {
        if (req.method === "POST" && req.url.endsWith("/auth/launch")) {
          return {
            status: 200,
            body: {
              status: "authenticated",
              ...TEST_ACTOR_FIELDS,
              theme: { locale: "ar", timezone: "Asia/Dubai" },
              expires_at: "2099-01-01T00:00:00Z",
            },
          };
        }
        return undefined;
      },
    });

    const booted = await store.bootstrap();
    expect(booted.phase).toBe("anonymous");
    expect(booted.hostEmbed?.enabled).toBe(true);

    expect(
      await store.handleHostMessage("https://evil.example", {
        type: HOST_LAUNCH_MESSAGE_TYPE,
        assertion: ASSERTION_FAKE,
      }),
    ).toBe("ignored");
    expect(
      await store.handleHostMessage("https://sis.school.example", {
        type: "wrong:type",
        assertion: ASSERTION_FAKE,
      }),
    ).toBe("ignored");
    expect(
      await store.handleHostMessage("https://sis.school.example", {
        type: HOST_LAUNCH_MESSAGE_TYPE,
        assertion: "",
      }),
    ).toBe("ignored");
    expect(
      await store.handleHostMessage("https://sis.school.example/path", {
        type: HOST_LAUNCH_MESSAGE_TYPE,
        assertion: ASSERTION_FAKE,
      }),
    ).toBe("ignored");
    expect(calls.filter((call) => call.url.endsWith("/auth/launch"))).toHaveLength(0);

    const outcome = await store.handleHostMessage("https://sis.school.example", {
      type: HOST_LAUNCH_MESSAGE_TYPE,
      assertion: ASSERTION_FAKE,
    });
    expect(outcome).toBe("launched");

    const state = store.getState();
    expect(state.phase).toBe("authenticated");
    expect(state.actor?.actorId).toBe("syn-actor-principal");
    expect(state.locale).toBe("ar");
    expect(state.direction).toBe("rtl");
    expect(state.timezone).toBe("Asia/Dubai");
    expect(state.authMethod).toBe("host_launch");
    expect(state.notice).toBe("signed_in");
    expect(state.expiresAt).toBe("2099-01-01T00:00:00Z");

    const launchCalls = calls.filter((call) => call.url.endsWith("/auth/launch"));
    expect(launchCalls).toHaveLength(1);
    expect(launchCalls[0].url).toBe("/api/enterprise/v1/auth/launch");
    expect(launchCalls[0].url).not.toContain(ASSERTION_FAKE);
    expect(launchCalls[0].body).toBe(JSON.stringify({ assertion: ASSERTION_FAKE }));
    expect(headerValue(launchCalls[0], "Authorization")).toBeUndefined();

    const stateJson = JSON.stringify(state);
    expect(stateJson).not.toContain(ASSERTION_FAKE);
    expect(stateJson).not.toContain("assertion");
    expect(JSON.stringify(store.getState())).not.toContain(ASSERTION_FAKE);
    expect(logSpy).not.toHaveBeenCalled();
    expect(errorSpy).not.toHaveBeenCalled();
  });

  it("ignores host launch messages when embedding is disabled", async () => {
    const { store, calls } = makeController({
      whoami: {
        status: 401,
        body: { status: "error", code: "AUTH_REQUIRED", message: "AUTH_REQUIRED" },
      },
    });
    await store.bootstrap();
    const outcome = await store.handleHostMessage("https://sis.school.example", {
      type: HOST_LAUNCH_MESSAGE_TYPE,
      assertion: ASSERTION_FAKE,
    });
    expect(outcome).toBe("ignored");
    expect(calls.filter((call) => call.url.endsWith("/auth/launch"))).toHaveLength(0);
    expect(store.getState().phase).toBe("anonymous");
  });

  it("validates allowed host origins strictly", () => {
    const allowed = ["https://sis.school.example"];
    expect(isAllowedHostOrigin("https://sis.school.example", allowed)).toBe(true);
    expect(isAllowedHostOrigin("https://sis.school.example", ["https://sis.school.example/"])).toBe(
      true,
    );
    expect(isAllowedHostOrigin("ftp://sis.school.example", allowed)).toBe(false);
    expect(isAllowedHostOrigin("null", allowed)).toBe(false);
    expect(isAllowedHostOrigin("https://sis.school.example/path", allowed)).toBe(false);
    expect(isAllowedHostOrigin("https://sis.school.example", [])).toBe(false);
    expect(isAllowedHostOrigin("https://sis.school.example", ["*"])).toBe(true);
    expect(isAllowedHostOrigin("http://sis.school.example", allowed)).toBe(false);
    expect(isAllowedHostOrigin("https://sis.school.example", "https://sis.school.example")).toBe(
      true,
    );
  });

  it("handles launch failures in plain language and rejects empty assertions", async () => {
    const { store, calls } = makeController({
      whoami: {
        status: 401,
        body: { status: "error", code: "AUTH_REQUIRED", message: "AUTH_REQUIRED" },
      },
      handler: (req) => {
        if (req.method === "POST" && req.url.endsWith("/auth/launch")) {
          return {
            status: 403,
            body: {
              status: "error",
              code: "HOST_EMBED_DENIED",
              message: "HOST_EMBED_DENIED",
              request_id: "req-synthetic-embed",
            },
          };
        }
        return undefined;
      },
    });
    await store.bootstrap();

    expect(await store.launch(ASSERTION_FAKE)).toBe(false);
    const failed = store.getState();
    expect(failed.phase).toBe("error");
    expect(failed.errorCode).toBe("HOST_EMBED_DENIED");
    expect(plainErrorMessage(failed.errorCode ?? "", "en")).not.toContain(
      "HOST_EMBED_DENIED",
    );
    expect(JSON.stringify(failed)).not.toContain(ASSERTION_FAKE);
    const launchCount = calls.filter((call) => call.url.endsWith("/auth/launch")).length;
    expect(launchCount).toBe(1);

    expect(await store.launch("   ")).toBe(false);
    expect(store.getState().errorCode).toBe("AUTH_REQUIRED");
    expect(calls.filter((call) => call.url.endsWith("/auth/launch")).length).toBe(
      launchCount,
    );
  });

  it("updates locale and direction and notifies subscribers", async () => {
    const { store } = makeController();
    await store.bootstrap();
    const seen: string[] = [];
    const unsubscribe = store.subscribe((state: SessionState) => {
      seen.push(`${state.locale}:${state.direction}`);
    });
    store.setLocale("ar");
    expect(store.getState().locale).toBe("ar");
    expect(store.getState().direction).toBe("rtl");
    store.setLocale("en");
    expect(store.getState().locale).toBe("en");
    expect(store.getState().direction).toBe("ltr");
    unsubscribe();
    store.setLocale("ar");
    expect(seen).toEqual(["ar:rtl", "en:ltr"]);
    expect(store.getState().locale).toBe("ar");
  });

  it("attaches and detaches the host message listener", () => {
    const { store } = makeController();
    const listeners: ((event: MessageEvent) => void)[] = [];
    const fakeWindow = {
      parent: {},
      addEventListener: (type: "message", listener: (event: MessageEvent) => void) => {
        if (type === "message") listeners.push(listener);
      },
      removeEventListener: (type: "message", listener: (event: MessageEvent) => void) => {
        if (type !== "message") return;
        const index = listeners.indexOf(listener);
        if (index >= 0) listeners.splice(index, 1);
      },
    };
    const detach = attachHostMessageListener(store, fakeWindow);
    expect(listeners).toHaveLength(1);
    detach();
    expect(listeners).toHaveLength(0);
  });
});
