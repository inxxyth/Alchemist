import { describe, expect, it } from "vitest";

import {
  clampHeight,
  isAllowedOrigin,
  looksLikeHostMessage,
  normalizeOrigins,
  parseOrigin,
  referrerOrigin,
  themeVariables,
  validateHostMessage,
  validateInternalPath,
} from "./hostBridge";

const ALLOWED = ["http://127.0.0.1:8000", "https://sis.example.test"];

describe("host origin allow-list", () => {
  it("accepts a bare http(s) origin and lower-cases it", () => {
    expect(parseOrigin("https://SIS.Example.Test")).toBe(
      "https://sis.example.test",
    );
    expect(parseOrigin("http://127.0.0.1:8000")).toBe("http://127.0.0.1:8000");
  });

  it("rejects a wildcard, a path, a scheme-less value and a bad port", () => {
    for (const value of [
      "*",
      "https://sis.example.test/app",
      "sis.example.test",
      "javascript:alert(1)",
      "http://127.0.0.1:99999",
      "",
      null,
    ]) {
      expect(parseOrigin(value)).toBeNull();
    }
  });

  it("normalises a manifest list and drops duplicates", () => {
    expect(
      normalizeOrigins([
        "http://127.0.0.1:8000",
        "HTTP://127.0.0.1:8000",
        "https://sis.example.test",
        "*",
        "https://sis.example.test/path",
      ]),
    ).toEqual(["http://127.0.0.1:8000", "https://sis.example.test"]);
  });

  it("matches origins exactly, never by prefix or port", () => {
    expect(isAllowedOrigin("http://127.0.0.1:8000", ALLOWED)).toBe(true);
    expect(isAllowedOrigin("http://127.0.0.1:8001", ALLOWED)).toBe(false);
    expect(isAllowedOrigin("http://127.0.0.1:8000.evil.test", ALLOWED)).toBe(
      false,
    );
    expect(isAllowedOrigin("https://sis.example.test", [])).toBe(false);
    expect(isAllowedOrigin("*", ALLOWED)).toBe(false);
  });

  it("reads the parent origin from a referrer only when it is a real origin", () => {
    expect(referrerOrigin("https://sis.example.test/dashboard?id=1")).toBe(
      "https://sis.example.test",
    );
    expect(referrerOrigin("")).toBeNull();
    expect(referrerOrigin("not a url")).toBeNull();
  });
});

describe("host message validation", () => {
  it("accepts resize, close, open, launch, theme and locale", () => {
    expect(validateHostMessage({ type: "alchemist:resize", height: 720 })).toEqual(
      { type: "alchemist:resize", height: 720 },
    );
    expect(validateHostMessage({ type: "alchemist:close" })).toEqual({
      type: "alchemist:close",
    });
    expect(validateHostMessage({ type: "alchemist:open", path: "/attendance" }))
      .toEqual({ type: "alchemist:open", path: "/attendance" });
    expect(
      validateHostMessage({ type: "alchemist:launch", assertion: "aaa.bbb" }),
    ).toEqual({ type: "alchemist:launch", assertion: "aaa.bbb" });
    expect(
      validateHostMessage({
        type: "alchemist:theme",
        theme: { primary: "#5e7a68", mode: "dark" },
      }),
    ).toEqual({
      type: "alchemist:theme",
      theme: { primary: "#5e7a68", mode: "dark" },
    });
    expect(validateHostMessage({ type: "alchemist:locale", locale: "ar" })).toEqual(
      { type: "alchemist:locale", locale: "ar" },
    );
  });

  it("refuses a role, tenant or permission over the bridge", () => {
    for (const key of ["role", "roles", "permission", "permissions", "school_id", "tenant", "token"]) {
      expect(
        validateHostMessage({
          type: "alchemist:launch",
          assertion: "aaa.bbb",
          [key]: "admin",
        }),
      ).toBeNull();
    }
  });

  it("refuses extra keys and unknown types", () => {
    expect(
      validateHostMessage({ type: "alchemist:close", height: 10 }),
    ).toBeNull();
    expect(validateHostMessage({ type: "alchemist:evil" })).toBeNull();
    expect(validateHostMessage({ type: "resize", height: 10 })).toBeNull();
    expect(validateHostMessage(null)).toBeNull();
    expect(validateHostMessage("alchemist:close")).toBeNull();
  });

  it("accepts only an internal path for open", () => {
    for (const path of [
      "https://evil.example",
      "//evil.example",
      "/../etc",
      "/app\\..\\x",
      "/has space",
      "",
    ]) {
      expect(validateHostMessage({ type: "alchemist:open", path })).toBeNull();
    }
    expect(validateInternalPath("/plugin")).toBe("/plugin");
    expect(validateInternalPath("/a/b?x=1")).toBe("/a/b?x=1");
  });

  it("validates a launch assertion shape without inspecting the token", () => {
    expect(validateHostMessage({ type: "alchemist:launch", assertion: "" }))
      .toBeNull();
    expect(validateHostMessage({ type: "alchemist:launch", assertion: "nodot" }))
      .toBeNull();
    expect(validateHostMessage({ type: "alchemist:launch", assertion: "a.b.c" }))
      .toBeNull();
  });

  it("validates theme values and never accepts an HTML string", () => {
    expect(
      validateHostMessage({
        type: "alchemist:theme",
        theme: { primary: "red" },
      }),
    ).toBeNull();
    expect(
      validateHostMessage({
        type: "alchemist:theme",
        theme: { primary: "#fff" },
      }),
    ).toBeNull();
    expect(
      validateHostMessage({
        type: "alchemist:theme",
        theme: { mode: "blue" },
      }),
    ).toBeNull();
    expect(
      validateHostMessage({
        type: "alchemist:theme",
        theme: { primary: "#5e7a68", html: "<b>x</b>" },
      }),
    ).toBeNull();
  });

  it("validates resize height and clamps the reported value", () => {
    expect(
      validateHostMessage({ type: "alchemist:resize", height: Number.NaN }),
    ).toBeNull();
    expect(validateHostMessage({ type: "alchemist:resize", height: 0 })).toBeNull();
    expect(clampHeight(100)).toBe(240);
    expect(clampHeight(99999)).toBe(4000);
    expect(clampHeight(712.4)).toBe(712);
    expect(clampHeight(Number.NaN)).toBe(240);
  });

  it("recognises a bridge-shaped payload only", () => {
    expect(looksLikeHostMessage({ type: "alchemist:close" })).toBe(true);
    expect(looksLikeHostMessage({ type: "alchemist:close", role: "admin" })).toBe(
      true,
    );
    expect(looksLikeHostMessage({ type: "other" })).toBe(false);
    expect(looksLikeHostMessage(null)).toBe(false);
  });

  it("builds CSS variables from a validated theme only", () => {
    expect(themeVariables({ primary: "#5e7a68", mode: "dark" })).toEqual({
      "--accent": "#5e7a68",
      "--host-mode": "dark",
    });
    expect(themeVariables(null)).toEqual({});
    expect(themeVariables({ primary: "red" })).toEqual({});
  });
});
