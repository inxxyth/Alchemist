// Host bridge helpers (ALAN-1 Day 18).
//
// Pure, DOM-free functions so the node-env vitest suite can pin the security
// decisions: which origins may talk to the iframe, which messages are allowed,
// and what a message can never carry. The React provider in
// `components/plugin/HostBridge.tsx` is the only caller that touches
// `window.postMessage`.
//
// Rules (PLAN §2.1, §11.1, §11.9):
//   * the allow-list is an exact origin match; `*` is never accepted;
//   * a message may not carry a role, a tenant or a permission;
//   * `open` takes an app path, never a URL;
//   * theme and locale are values, never HTML or script.

export const HOST_PREFIX = "alchemist:";

export type HostMessage =
  | { type: "alchemist:resize"; height: number }
  | { type: "alchemist:close" }
  | { type: "alchemist:open"; path: string }
  | { type: "alchemist:launch"; assertion: string }
  | { type: "alchemist:theme"; theme: HostTheme }
  | { type: "alchemist:locale"; locale: "en" | "ar" };

export interface HostTheme {
  primary?: string;
  mode?: "light" | "dark";
}

/** Keys that would turn the bridge into an authority channel. */
export const FORBIDDEN_MESSAGE_KEYS: readonly string[] = [
  "role",
  "roles",
  "permission",
  "permissions",
  "school_id",
  "tenant",
  "tenant_id",
  "token",
];

const ORIGIN_RE = /^https?:\/\/[A-Za-z0-9.-]+(?::[0-9]{1,5})?$/;
const PRIMARY_RE = /^#[0-9A-Fa-f]{6}$/;
const MAX_ASSERTION = 8192;

/** A bare `scheme://host[:port]`, lower-cased, or null. Paths are rejected. */
export function parseOrigin(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!text || text === "*" || !ORIGIN_RE.test(text)) return null;
  const port = text.match(/:([0-9]{1,5})$/);
  if (port && Number(port[1]) > 65535) return null;
  return text.toLowerCase();
}

/** Normalise a manifest list, dropping anything that is not a bare origin. */
export function normalizeOrigins(values: unknown): string[] {
  if (!Array.isArray(values)) return [];
  const seen = new Set<string>();
  for (const value of values) {
    const origin = parseOrigin(value);
    if (origin) seen.add(origin);
  }
  return [...seen];
}

export function isAllowedOrigin(
  origin: unknown,
  allowlist: readonly string[],
): boolean {
  const candidate = parseOrigin(origin);
  if (!candidate) return false;
  return allowlist.some((entry) => parseOrigin(entry) === candidate);
}

/** An app path the host may `open`. No URL, no traversal, no whitespace. */
export function validateInternalPath(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const path = value.trim();
  if (!path.startsWith("/") || path.startsWith("//")) return null;
  if (path.includes("..") || path.includes("\\") || /\s/.test(path)) return null;
  if (path.length > 200) return null;
  return path;
}

function plainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function hasForbiddenKey(data: Record<string, unknown>): boolean {
  return Object.keys(data).some((key) =>
    FORBIDDEN_MESSAGE_KEYS.includes(key.toLowerCase()),
  );
}

function onlyKeys(data: Record<string, unknown>, allowed: readonly string[]): boolean {
  return Object.keys(data).every((key) => allowed.includes(key));
}

function validateTheme(value: unknown): HostTheme | null {
  if (!plainObject(value)) return null;
  if (!onlyKeys(value, ["primary", "mode"])) return null;
  const theme: HostTheme = {};
  if (value.primary !== undefined) {
    if (typeof value.primary !== "string" || !PRIMARY_RE.test(value.primary)) {
      return null;
    }
    theme.primary = value.primary;
  }
  if (value.mode !== undefined) {
    if (value.mode !== "light" && value.mode !== "dark") return null;
    theme.mode = value.mode;
  }
  return theme;
}

/**
 * Validate one inbound message. `null` means "ignore it": unknown type, an
 * extra key, a forbidden authority key, a malformed value, or a token where a
 * value belongs. Callers still check `event.origin` before acting.
 */
export function validateHostMessage(value: unknown): HostMessage | null {
  if (!plainObject(value)) return null;
  if (hasForbiddenKey(value)) return null;
  const type = value.type;
  if (typeof type !== "string" || !type.startsWith(HOST_PREFIX)) return null;
  const name = type.slice(HOST_PREFIX.length);
  switch (name) {
    case "resize": {
      if (!onlyKeys(value, ["type", "height"])) return null;
      const height = value.height;
      if (typeof height !== "number" || !Number.isFinite(height)) return null;
      if (height <= 0 || height > 20000) return null;
      return { type: "alchemist:resize", height };
    }
    case "close":
      return onlyKeys(value, ["type"]) ? { type: "alchemist:close" } : null;
    case "open": {
      if (!onlyKeys(value, ["type", "path"])) return null;
      const path = validateInternalPath(value.path);
      return path ? { type: "alchemist:open", path } : null;
    }
    case "launch": {
      if (!onlyKeys(value, ["type", "assertion"])) return null;
      const assertion = value.assertion;
      if (typeof assertion !== "string") return null;
      if (!assertion.trim() || assertion.length > MAX_ASSERTION) return null;
      if (assertion.split(".").length !== 2) return null;
      return { type: "alchemist:launch", assertion };
    }
    case "theme": {
      if (!onlyKeys(value, ["type", "theme"])) return null;
      const theme = validateTheme(value.theme);
      return theme ? { type: "alchemist:theme", theme } : null;
    }
    case "locale": {
      if (!onlyKeys(value, ["type", "locale"])) return null;
      if (value.locale !== "en" && value.locale !== "ar") return null;
      return { type: "alchemist:locale", locale: value.locale };
    }
    default:
      return null;
  }
}

/** Keep a reported height inside a sane panel range. */
export function clampHeight(value: number, min = 240, max = 4000): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, Math.round(value)));
}

/** CSS custom properties for a host theme. Values only — never HTML. */
export function themeVariables(theme: HostTheme | null | undefined): Record<string, string> {
  const vars: Record<string, string> = {};
  if (!theme) return vars;
  if (theme.primary && PRIMARY_RE.test(theme.primary)) {
    vars["--accent"] = theme.primary;
  }
  if (theme.mode === "light" || theme.mode === "dark") {
    vars["--host-mode"] = theme.mode;
  }
  return vars;
}

/** Does a foreign payload look like it was addressed to this bridge? */
export function looksLikeHostMessage(value: unknown): boolean {
  return (
    plainObject(value) &&
    typeof value.type === "string" &&
    value.type.startsWith(HOST_PREFIX)
  );
}

/** The app origin of a referrer (browser-set), or null. */
export function referrerOrigin(referrer: string): string | null {
  if (!referrer) return null;
  try {
    const url = new URL(referrer);
    return parseOrigin(url.origin);
  } catch {
    return null;
  }
}
