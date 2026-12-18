import { afterEach, describe, expect, it, vi } from "vitest";

import { refusalHeadline } from "../i18n/i18n";
import {
  EnterpriseApi,
  EnterpriseApiError,
  plainErrorMessage,
  plainErrorMessageFor,
} from "./api";
import { headerValue, makeFetch, TEST_META } from "./testSupport";

const TOKEN_FAKE = "synthetic-csrf-token-001";
const ASSERTION_FAKE = "synthetic-assertion-token-001";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("enterprise app API client", () => {
  it("loads public meta with cookie credentials and no CSRF header on GET", async () => {
    const { fetchImpl, calls } = makeFetch(() => ({ status: 200, body: TEST_META }));
    const api = new EnterpriseApi({
      fetchImpl,
      timeoutMs: 1000,
      readCookie: () => TOKEN_FAKE,
    });

    const meta = await api.getMeta();

    expect(meta.feature_flags["enterprise.today.v1"]).toBe(false);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("/api/enterprise/v1/meta");
    expect(calls[0].url).not.toContain(TOKEN_FAKE);
    expect(calls[0].method).toBe("GET");
    expect(calls[0].credentials).toBe("include");
    expect(headerValue(calls[0], "X-CSRF-Token")).toBeUndefined();
    expect(headerValue(calls[0], "Authorization")).toBeUndefined();
  });

  it("sends the CSRF cookie value in the header on verify and revoke", async () => {
    const requestedCookies: string[] = [];
    const { fetchImpl, calls } = makeFetch((req) => {
      if (req.url.endsWith("/auth/verify")) {
        return { status: 200, body: { ok: true, status: "verified" } };
      }
      return { status: 200, body: { status: "revoked", actor_id: "syn-actor-principal" } };
    });
    const api = new EnterpriseApi({
      fetchImpl,
      timeoutMs: 1000,
      readCookie: (name) => {
        requestedCookies.push(name);
        return name === "alan_csrf" ? TOKEN_FAKE : null;
      },
    });

    await api.verify();
    await api.revoke();

    expect(requestedCookies).toEqual(["alan_csrf", "alan_csrf"]);
    expect(calls).toHaveLength(2);
    for (const call of calls) {
      expect(call.method).toBe("POST");
      expect(call.credentials).toBe("include");
      expect(headerValue(call, "X-CSRF-Token")).toBe(TOKEN_FAKE);
      expect(call.url).not.toContain(TOKEN_FAKE);
    }
    expect(calls[0].url).toBe("/api/enterprise/v1/auth/verify");
    expect(calls[1].url).toBe("/api/enterprise/v1/auth/revoke");
  });

  it("adopts CSRF cookie and header names configured from host", async () => {
    const { fetchImpl, calls } = makeFetch(() => ({ status: 200, body: { ok: true } }));
    const api = new EnterpriseApi({
      fetchImpl,
      timeoutMs: 1000,
      readCookie: (name) => (name === "alt_csrf" ? "alt-token" : null),
    });
    api.configureSession({ csrfCookieName: "alt_csrf", csrfHeader: "X-Alt-CSRF" });

    await api.verify();

    expect(headerValue(calls[0], "X-Alt-CSRF")).toBe("alt-token");
    expect(headerValue(calls[0], "X-CSRF-Token")).toBeUndefined();
  });

  it("keeps optional bearer and API-key credentials in memory only", async () => {
    const { fetchImpl, calls } = makeFetch(() => ({ status: 200, body: TEST_META }));
    const api = new EnterpriseApi({
      fetchImpl,
      timeoutMs: 1000,
      bearerToken: "memory-bearer-synthetic",
      apiKey: "memory-apikey-synthetic",
    });

    await api.getMeta();
    expect(headerValue(calls[0], "Authorization")).toBe("Bearer memory-bearer-synthetic");
    expect(headerValue(calls[0], "X-API-Key")).toBe("memory-apikey-synthetic");
    expect(calls[0].url).not.toContain("memory-bearer-synthetic");
    expect(calls[0].url).not.toContain("memory-apikey-synthetic");

    api.clearMemoryCredentials();
    await api.getMeta();
    expect(headerValue(calls[1], "Authorization")).toBeUndefined();
    expect(headerValue(calls[1], "X-API-Key")).toBeUndefined();
  });

  it("posts a launch assertion in the body, never in the URL", async () => {
    const { fetchImpl, calls } = makeFetch(() => ({
      status: 200,
      body: { status: "authenticated", ...TEST_META, actor_id: "syn-actor-principal" },
    }));
    const api = new EnterpriseApi({ fetchImpl, timeoutMs: 1000 });

    await api.launch(ASSERTION_FAKE);

    expect(calls[0].url).toBe("/api/enterprise/v1/auth/launch");
    expect(calls[0].url).not.toContain(ASSERTION_FAKE);
    expect(calls[0].body).toBe(JSON.stringify({ assertion: ASSERTION_FAKE }));
  });

  it("normalizes error envelopes to plain language without machine-code headlines", async () => {
    const { fetchImpl } = makeFetch(() => ({
      status: 403,
      body: {
        status: "error",
        code: "ACL_DENIED",
        message: "ACL_DENIED",
        request_id: "req-synthetic-403",
      },
    }));
    const api = new EnterpriseApi({ fetchImpl, timeoutMs: 1000 });

    let caught: unknown;
    try {
      await api.whoami();
    } catch (error) {
      caught = error;
    }

    expect(caught).toBeInstanceOf(EnterpriseApiError);
    const apiError = caught as EnterpriseApiError;
    expect(apiError.code).toBe("ACL_DENIED");
    expect(apiError.status).toBe(403);
    expect(apiError.requestId).toBe("req-synthetic-403");
    expect(apiError.kind).toBe("forbidden");
    expect(apiError.message).not.toContain("ACL_DENIED");
    expect(apiError.message).toBe(refusalHeadline("ACL_DENIED", "en"));
    expect(apiError.userMessage("ar")).toBe(refusalHeadline("ACL_DENIED", "ar"));
    expect(apiError.userMessage("ar")).not.toContain("ACL_DENIED");
    expect(apiError.message.trim()).not.toBe(apiError.code);
  });

  it("treats a refusal envelope as a plain refusal with missing and next steps", async () => {
    const { fetchImpl } = makeFetch(() => ({
      status: 200,
      body: {
        status: "refused",
        code: "NO_EVIDENCE",
        message: "NO_EVIDENCE",
        missing: ["The attendance record for this week."],
        next_steps: ["Ask the school office to sync attendance."],
      },
    }));
    const api = new EnterpriseApi({ fetchImpl, timeoutMs: 1000 });

    await expect(api.getMeta()).rejects.toMatchObject({
      name: "EnterpriseApiError",
      code: "NO_EVIDENCE",
      kind: "refusal",
    });

    try {
      await api.getMeta();
    } catch (error) {
      const apiError = error as EnterpriseApiError;
      expect(apiError.message).toBe(refusalHeadline("NO_EVIDENCE", "en"));
      expect(apiError.message).not.toContain("NO_EVIDENCE");
      expect(apiError.missing?.[0]).toContain("attendance record");
      expect(apiError.nextSteps?.[0]).toContain("sync attendance");
    }
  });

  it("normalizes network errors, timeouts and unknown codes", async () => {
    const networkApi = new EnterpriseApi({
      fetchImpl: async () => {
        throw new Error("socket closed");
      },
      timeoutMs: 1000,
    });
    await expect(networkApi.getMeta()).rejects.toMatchObject({
      code: "NETWORK_ERROR",
    });

    const timeoutApi = new EnterpriseApi({
      fetchImpl: () => new Promise<Response>(() => {}),
      timeoutMs: 8,
    });
    let timedOut: EnterpriseApiError | null = null;
    try {
      await timeoutApi.getMeta();
    } catch (error) {
      timedOut = error as EnterpriseApiError;
    }
    expect(timedOut?.code).toBe("TIMEOUT");
    expect(timedOut?.message).not.toBe("TIMEOUT");

    const serverApi = new EnterpriseApi({
      fetchImpl: async () =>
        ({
          ok: false,
          status: 500,
          json: async () => ({
            status: "error",
            code: "INTERNAL_BOOM",
            message: "INTERNAL_BOOM",
          }),
          headers: { get: () => null },
        }) as unknown as Response,
      timeoutMs: 1000,
    });
    let serverError: EnterpriseApiError | null = null;
    try {
      await serverApi.getMeta();
    } catch (error) {
      serverError = error as EnterpriseApiError;
    }
    expect(serverError?.code).toBe("INTERNAL_BOOM");
    expect(serverError?.message).not.toContain("INTERNAL_BOOM");
    expect(plainErrorMessage("INTERNAL_BOOM", "en")).not.toContain("INTERNAL_BOOM");
    expect(plainErrorMessageFor(serverError, "ar")).not.toContain("INTERNAL_BOOM");
  });

  it("never logs tokens or errors", async () => {
    const logSpy = vi.spyOn(console, "log").mockImplementation(() => {});
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const { fetchImpl } = makeFetch(() => ({
      status: 401,
      body: { status: "error", code: "AUTH_REQUIRED", message: "AUTH_REQUIRED" },
    }));
    const api = new EnterpriseApi({
      fetchImpl,
      timeoutMs: 1000,
      readCookie: () => TOKEN_FAKE,
      bearerToken: "memory-bearer-synthetic",
    });
    await expect(api.launch(ASSERTION_FAKE)).rejects.toBeInstanceOf(EnterpriseApiError);
    expect(logSpy).not.toHaveBeenCalled();
    expect(warnSpy).not.toHaveBeenCalled();
    expect(errorSpy).not.toHaveBeenCalled();
  });
});
