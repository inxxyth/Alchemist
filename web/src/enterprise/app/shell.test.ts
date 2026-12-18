import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { DEFAULT_ENTERPRISE_FLAGS } from "../features";
import { isMachineCodeHeadline, refusalHeadline } from "../i18n/i18n";
import { AppShell, ErrorFallback, type AppShellProps } from "./AppShell";
import { appT } from "./i18n";
import type { SessionState } from "./session";
import { TEST_ACTOR_FIELDS, TEST_HOST, TEST_META } from "./testSupport";

function baseState(overrides: Partial<SessionState> = {}): SessionState {
  return {
    phase: "authenticated",
    actor: {
      actorId: TEST_ACTOR_FIELDS.actor_id,
      actorType: TEST_ACTOR_FIELDS.actor_type,
      groupId: TEST_ACTOR_FIELDS.group_id,
      schoolId: TEST_ACTOR_FIELDS.school_id,
      roles: TEST_ACTOR_FIELDS.roles,
      scopes: TEST_ACTOR_FIELDS.scopes,
    },
    authMethod: "cookie",
    expiresAt: "2099-01-01T00:00:00Z",
    meta: TEST_META,
    host: TEST_HOST,
    hostEmbed: TEST_HOST.host_embed ?? null,
    flags: { ...DEFAULT_ENTERPRISE_FLAGS },
    locale: "en",
    direction: "ltr",
    timezone: "Asia/Dubai",
    busy: false,
    notice: null,
    errorCode: null,
    ...overrides,
  };
}

function renderShell(
  state: SessionState,
  path = "/",
  props: Partial<AppShellProps> = {},
): string {
  return renderToStaticMarkup(
    createElement(AppShell, { state, path, ...props }),
  );
}

function visibleText(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/&#39;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();
}

describe("enterprise app shell", () => {
  it("renders skip link, header, nav landmark and main landmark in order", () => {
    const state = baseState({ phase: "booting", actor: null });
    const html = renderShell(state);

    expect(html).toContain('class="alan-app-skip-link"');
    expect(html).toContain('href="#alan-app-main"');
    expect(html).toContain("<header");
    expect(html).toContain("<nav");
    expect(html).toContain('aria-label="Workspace sections"');
    expect(html).toContain("<main");
    expect(html).toContain('id="alan-app-main"');
    expect(html).toContain('class="alan-app-main"');
    expect(html).toContain('lang="en"');
    expect(html).toContain('dir="ltr"');
    expect(html).toContain('data-session-phase="booting"');
    expect(html.indexOf("alan-app-skip-link")).toBeLessThan(html.indexOf("<header"));
    expect(html.indexOf("<header")).toBeLessThan(html.indexOf('id="alan-app-main"'));

    expect(html).toContain('role="status"');
    expect(html).toContain('data-state="loading"');
    expect(visibleText(html)).toContain(appT("loadingTitle", "en"));
  });

  it("hides flagged surfaces in nav until flags are true", () => {
    const hiddenHtml = renderShell(baseState(), "/");
    expect(hiddenHtml).toContain('href="#/work-queue"');
    expect(hiddenHtml).toContain('href="#/graph-memory"');
    expect(hiddenHtml).toContain('href="#/connect-admin"');
    expect(hiddenHtml).not.toContain('href="#/today"');
    expect(hiddenHtml).not.toContain('href="#/ask-work"');
    expect(hiddenHtml).not.toContain('href="#/investigate"');
    expect(hiddenHtml).not.toContain('href="#/library"');

    const shownHtml = renderShell(
      baseState({
        flags: {
          ...DEFAULT_ENTERPRISE_FLAGS,
          "enterprise.today.v1": true,
          "enterprise.ask_work.v1": true,
          "enterprise.skills.v1": true,
        },
      }),
      "/today",
    );
    expect(shownHtml).toContain('href="#/today"');
    expect(shownHtml).toContain('href="#/ask-work"');
    expect(shownHtml).toContain('href="#/library"');
    expect(shownHtml).not.toContain('href="#/investigate"');
    expect(shownHtml).toContain('aria-current="page"');
  });

  it("shows an honest not-connected state for enabled but unwired surfaces", () => {
    const state = baseState({
      flags: { ...DEFAULT_ENTERPRISE_FLAGS, "enterprise.today.v1": true },
    });
    const html = renderShell(state, "/today");
    const text = visibleText(html);

    expect(html).toContain('data-surface="today"');
    expect(html).toContain('data-unavailable-reason="not-connected"');
    expect(html).toContain('data-refusal-code="SURFACE_NOT_CONNECTED"');
    expect(text).toContain("Today");
    expect(text).toContain("isn't connected yet");
    expect(text).toContain("Nothing here is sample or invented data.");
    expect(text).toContain("Welcome, Principal");
    expect(text).toContain("Verify session");
    expect(text).toContain("Sign out");
    expect(text).not.toContain("SURFACE_NOT_CONNECTED");
    expect(isMachineCodeHeadline(appT("notConnectedTitle", "en"))).toBe(false);
  });

  it("shows a plain-language flag-disabled state for hidden direct routes", () => {
    const html = renderShell(baseState(), "/library");
    const text = visibleText(html);

    expect(html).toContain('data-surface="library"');
    expect(html).toContain('data-unavailable-reason="flag-disabled"');
    expect(html).toContain('data-refusal-code="FEATURE_NOT_ENABLED"');
    expect(text).toContain("This section isn't switched on yet");
    expect(text).not.toContain("FEATURE_NOT_ENABLED");
    expect(html).not.toContain('href="#/library"');
  });

  it("handles unknown routes honestly", () => {
    const html = renderShell(baseState(), "/missing");
    const text = visibleText(html);
    expect(html).toContain('data-route="not-found"');
    expect(text).toContain("I couldn't find that page");
    expect(text).toContain("Open the first available section");
  });

  it("renders anonymous, expired and error states with plain language", () => {
    const anonymous = renderShell(
      baseState({ phase: "anonymous", actor: null }),
      "/today",
    );
    const anonymousText = visibleText(anonymous);
    expect(anonymous).toContain('data-session-phase="anonymous"');
    expect(anonymousText).toContain("You're not signed in yet");
    expect(anonymousText).toContain("This workspace opens from your school's sign-in page.");
    expect(anonymousText).toContain("Check sign-in again");
    expect(anonymousText).not.toContain("Sign out");

    const embedded = renderShell(
      baseState({
        phase: "anonymous",
        actor: null,
        hostEmbed: { enabled: true, frame_ancestors: ["https://sis.school.example"] },
      }),
    );
    expect(visibleText(embedded)).toContain("Ask your school workspace");

    const expired = renderShell(baseState({ phase: "expired", actor: null }));
    expect(visibleText(expired)).toContain("Your session has expired");
    expect(visibleText(expired)).toContain("Check sign-in again");
    expect(expired).toContain('data-state="expired"');

    const error = renderShell(
      baseState({ phase: "error", actor: null, errorCode: "GATE_BLOCKED" }),
    );
    const errorText = visibleText(error);
    expect(error).toContain('role="alert"');
    expect(error).toContain('data-error-code="GATE_BLOCKED"');
    expect(errorText).toContain(refusalHeadline("GATE_BLOCKED", "en"));
    expect(errorText).not.toContain("GATE_BLOCKED");
    expect(errorText).toContain("Try again");
  });

  it("never shows bare machine-code headlines for refusal codes in en or ar", () => {
    const codes = ["NO_EVIDENCE", "GATE_BLOCKED", "ACL_DENIED", "TENANT_DENIED"];
    for (const locale of ["en", "ar"] as const) {
      for (const code of codes) {
        const html = renderShell(
          baseState({
            phase: "error",
            actor: null,
            locale,
            direction: locale === "ar" ? "rtl" : "ltr",
            errorCode: code,
          }),
        );
        const text = visibleText(html);
        expect(html).toContain(`data-error-code="${code}"`);
        const headline = refusalHeadline(code, locale);
        expect(isMachineCodeHeadline(headline)).toBe(false);
        expect(text).toContain(headline);
        expect(text).not.toContain(code);
      }
    }
  });

  it("renders Arabic with rtl direction, Arabic labels and role greeting", () => {
    const html = renderShell(
      baseState({
        locale: "ar",
        direction: "rtl",
        flags: { ...DEFAULT_ENTERPRISE_FLAGS, "enterprise.today.v1": true },
      }),
      "/today",
    );
    const text = visibleText(html);

    expect(html).toContain('lang="ar"');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain('data-dir="rtl"');
    expect(html).toContain('aria-label="أقسام مساحة العمل"');
    expect(text).toContain(appT("skipLink", "ar"));
    expect(text).toContain("مرحباً");
    expect(text).toContain("المدير");
    expect(text).toContain("اليوم");
    expect(text).toContain(appT("notConnectedTitle", "ar"));
    expect(text).not.toContain("SURFACE_NOT_CONNECTED");

    const arabicError = renderShell(
      baseState({
        phase: "error",
        actor: null,
        locale: "ar",
        direction: "rtl",
        errorCode: "NO_EVIDENCE",
      }),
    );
    expect(arabicError).toContain('lang="ar"');
    expect(arabicError).toContain('dir="rtl"');
    expect(visibleText(arabicError)).toContain(refusalHeadline("NO_EVIDENCE", "ar"));
    expect(visibleText(arabicError)).not.toContain("NO_EVIDENCE");
  });

  it("shows notices and disables session actions while busy", () => {
    const html = renderShell(
      baseState({ notice: "signed_out", busy: true }),
      "/work-queue",
    );
    expect(visibleText(html)).toContain(appT("signedOutNotice", "en"));
    expect(html).toContain("alan-app-banner");
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-busy="true"');
    expect(html).toContain("disabled");
  });

  it("renders the error fallback without stack traces or machine codes", () => {
    const en = renderToStaticMarkup(createElement(ErrorFallback, { locale: "en" }));
    expect(en).toContain('role="alert"');
    expect(visibleText(en)).toContain(appT("errorBoundaryTitle", "en"));
    expect(visibleText(en)).toContain(appT("errorBoundaryBody", "en"));
    expect(visibleText(en)).toContain("Reload");
    expect(visibleText(en)).not.toContain("Error:");
    expect(isMachineCodeHeadline(appT("errorBoundaryTitle", "en"))).toBe(false);

    const ar = renderToStaticMarkup(createElement(ErrorFallback, { locale: "ar" }));
    expect(ar).toContain('lang="ar"');
    expect(ar).toContain('dir="rtl"');
    expect(visibleText(ar)).toContain(appT("errorBoundaryTitle", "ar"));
  });

  it("renders a connected surface through renderSurface without breaking fallback", () => {
    const state = baseState({
      flags: { ...DEFAULT_ENTERPRISE_FLAGS, "enterprise.today.v1": true },
    });
    const html = renderShell(state, "/today", {
      renderSurface: (surface) =>
        surface.id === "today"
          ? createElement(
              "section",
              { "data-test-surface": "today", "data-live": "true" },
              "Connected live surface",
            )
          : null,
    });
    expect(html).toContain('data-test-surface="today"');
    expect(html).toContain('data-live="true"');
    expect(html).toContain("Connected live surface");
    expect(html).not.toContain('data-unavailable-reason="not-connected"');

    const noRenderer = renderShell(state, "/today");
    expect(noRenderer).toContain('data-unavailable-reason="not-connected"');
  });

  it("renders library, graph-memory and connect-admin through renderSurface", () => {
    const state = baseState({
      flags: {
        ...DEFAULT_ENTERPRISE_FLAGS,
        "enterprise.skills.v1": true,
      },
    });
    for (const [path, id] of [
      ["/library", "library"],
      ["/graph-memory", "graph-memory"],
      ["/connect-admin", "connect-admin"],
    ] as const) {
      const html = renderShell(state, path, {
        renderSurface: (surface) =>
          surface.id === id
            ? createElement(
                "section",
                { "data-test-surface": id, "data-live": "true" },
                `Connected ${id} surface`,
              )
            : null,
      });
      expect(html).toContain(`data-test-surface="${id}"`);
      expect(html).toContain(`data-live="true"`);
      expect(html).not.toContain('data-unavailable-reason="not-connected"');
    }
  });
});
