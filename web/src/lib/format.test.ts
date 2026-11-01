import { afterEach, describe, expect, it } from "vitest";
import { formatMoney, formatPercent, humanize, isEmbed, riskTone, truncate } from "./format";
import { branding, translate } from "./branding";
import {
  ApiError,
  api,
  apiUrl,
  appBase,
  clearSession,
  getSessionToken,
} from "../api/client";

afterEach(() => {
  clearSession();
});

describe("format helpers", () => {
  it("formats money with grouping and currency", () => {
    expect(formatMoney(1234.5, "AED")).toBe("AED 1,234.50");
    expect(formatMoney(0, "AED")).toBe("AED 0.00");
  });

  it("formats fractional and whole percentages", () => {
    expect(formatPercent(0.912)).toBe("91.2%");
    expect(formatPercent(87.4)).toBe("87.4%");
    expect(formatPercent(null)).toBe("—");
  });

  it("humanises snake case identifiers", () => {
    expect(humanize("VACCINATION_EXPIRED")).toBe("Vaccination expired");
    expect(humanize("pending_human_approval")).toBe("Pending human approval");
  });

  it("maps risk types onto reserved status tones", () => {
    expect(riskTone("VACCINATION_EXPIRED")).toBe("critical");
    expect(riskTone("CHRONIC_ATTENDANCE")).toBe("warning");
    expect(riskTone("FEE_OVERDUE")).toBe("serious");
    expect(riskTone("OTHER")).toBe("good");
  });

  it("detects embed mode", () => {
    expect(isEmbed("?embed=1")).toBe(true);
    expect(isEmbed("?embed=0")).toBe(false);
    expect(isEmbed("?embed=true")).toBe(true);
    expect(isEmbed("")).toBe(false);
  });

  it("truncates without cutting words when possible", () => {
    expect(truncate("short", 20)).toBe("short");
    expect(truncate("abcdefghij", 5)).toBe("abcd…");
  });

  it("ships English and Arabic navigation labels", () => {
    expect(branding.locales).toEqual(["en", "ar"]);
    expect(translate("en", "dashboard")).toBe("Dashboard");
    expect(translate("ar", "dashboard")).toBe("لوحة المعلومات");
  });
});

describe("api client", () => {
  it("joins relative paths without a trailing slash", () => {
    expect(apiUrl("/health")).toMatch(/\/health$/);
  });

  it("derives the app base in a non-browser environment", () => {
    expect(appBase()).toBe("");
  });

  it("carries status and detail on ApiError", () => {
    const err = new ApiError(403, { detail: "denied" }, "refused");
    expect(err.status).toBe(403);
    expect(err.message).toBe("refused");
    expect(err.detail).toEqual({ detail: "denied" });
  });

  it("exchanges a service key for a bearer session and never stores it", async () => {
    const original = globalThis.fetch;
    const calls: { url: string; headers: Headers }[] = [];
    const auth = {
      status: "OK",
      token: "session-token-g3",
      token_type: "Bearer",
      expires_in: 1800,
      expires_at: 2_000_000_000,
      user: {
        person_id: "service",
        name: "Service integration",
        email: null,
        role: "service",
        school_id: "default",
      },
      permissions: ["dashboard", "compliance"],
    };
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), headers: new Headers(init?.headers) });
      return new Response(JSON.stringify(auth), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;
    try {
      const response = await api.createSession("test-service-key");
      expect(response.token).toBe("session-token-g3");
      expect(getSessionToken()).toBe("session-token-g3");
      expect(calls[0].url).toMatch(/\/api\/v1\/auth\/session$/);
      expect(calls[0].headers.get("X-API-Key")).toBe("test-service-key");
      expect(calls[0].headers.get("Authorization")).toBeNull();

      await api.me();
      expect(calls[1].headers.get("Authorization")).toBe("Bearer session-token-g3");
      expect(calls[1].headers.get("X-API-Key")).toBeNull();
    } finally {
      globalThis.fetch = original;
    }
  });

  it("uses the bearer session for health calls and clears it on logout", async () => {
    const original = globalThis.fetch;
    const seen: Headers[] = [];
    let call = 0;
    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      seen.push(new Headers(init?.headers));
      call += 1;
      const body =
        call === 1
          ? {
              status: "OK",
              token: "session-token-g3",
              token_type: "Bearer",
              expires_in: 1800,
              expires_at: 2_000_000_000,
              user: {
                person_id: "service",
                name: "Service integration",
                email: null,
                role: "service",
                school_id: "default",
              },
              permissions: ["dashboard"],
            }
          : { status: "healthy" };
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;
    try {
      await api.createSession("test-service-key");
      await api.health();
      expect(seen[1].get("Authorization")).toBe("Bearer session-token-g3");
      await api.logout();
      expect(getSessionToken()).toBeNull();
    } finally {
      globalThis.fetch = original;
    }
  });
});
