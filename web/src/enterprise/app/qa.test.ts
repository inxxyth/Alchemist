/// <reference types="vite/client" />
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import appHtml from "../../../enterprise-app.html?raw";
import { AdvancedView, type AdvancedState } from "./surfaces/advanced/AdvancedSurface";
import { ConnectAdminView, type ConnectAdminState } from "./surfaces/connect-admin/ConnectAdminSurface";
import { GraphMemoryView, type GraphMemoryViewState } from "./surfaces/graph-memory/GraphMemorySurface";
import { LibraryApiError, LibraryView, type LibraryViewState } from "./surfaces/library/LibrarySurface";

const productionModules = import.meta.glob(["./**/*.{ts,tsx}", "!./**/*.test.ts", "!./testSupport.ts"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const FORBIDDEN_FIXTURE_PATTERNS: Array<[string, RegExp]> = [
  ["lorem ipsum", /lorem ipsum/i],
  ["John Doe", /john\s+doe/i],
  ["Jane Doe", /jane\s+doe/i],
  ["Acme", /\bacme\b/i],
  ["demo data", /\bdemo\s+data\b/i],
  ["fake data", /\bfake\s+data\b/i],
  ["TODO/FIXME", /\b(?:TODO|FIXME)\b/],
  ["example.com", /example\.com/i],
  ["student@example", /student@example/i],
  ["UAE phone", /\+971\s?5\d{8}|05\d{8}/],
];

const FORBIDDEN_PRODUCTION_IMPORTS = [
  /enterprise_preview_api/,
  /enterprise-review\.html"?\s*;/,
  /from\s+["'][^"']*\/preview\//,
];

function visible(html: string): string {
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

describe("production QA static guard", () => {
  it("scans every production app module and the app entry", () => {
    expect(Object.keys(productionModules).length).toBeGreaterThan(10);
    expect(appHtml).toContain('src="/src/enterprise/app/main.tsx"');
    expect(appHtml).toContain('lang="en"');
    expect(appHtml).not.toContain("enterprise_preview_api");
    expect(appHtml).not.toContain("enterprise-review");
  });

  it("contains no fixture, demo or placeholder PII text in production paths", () => {
    const findings: string[] = [];
    for (const [file, source] of Object.entries(productionModules)) {
      for (const [label, pattern] of FORBIDDEN_FIXTURE_PATTERNS) {
        if (pattern.test(source)) findings.push(`${file}: ${label}`);
      }
    }
    expect(findings).toEqual([]);
  });

  it("keeps the production shell off the preview harness", () => {
    const findings: string[] = [];
    for (const [file, source] of Object.entries(productionModules)) {
      for (const pattern of FORBIDDEN_PRODUCTION_IMPORTS) {
        if (pattern.test(source)) findings.push(`${file}: ${pattern}`);
      }
    }
    expect(findings).toEqual([]);
  });

  it("gives every button an explicit type so forms never submit accidentally", () => {
    const findings: string[] = [];
    for (const [file, source] of Object.entries(productionModules)) {
      for (const match of source.matchAll(/<button\b([^>]*)>/g)) {
        if (!/\btype=/.test(match[1])) findings.push(`${file}: ${match[0]}`);
      }
    }
    expect(findings).toEqual([]);
  });

  it("keeps production HTML semantic and accessible", () => {
    expect(appHtml).toContain('<div id="root"></div>');
    expect(appHtml).toContain('name="viewport"');
    expect(appHtml).toContain("color-scheme");
    expect(appHtml).toContain("<noscript>");
    for (const [file, source] of Object.entries(productionModules)) {
      if (/<img\b/.test(source)) {
        for (const match of source.matchAll(/<img\b([^>]*)>/g)) {
          expect(match[1], `${file} img needs alt`).toContain("alt=");
        }
      }
    }
  });
});

describe("QA accessibility and RTL across new surfaces", () => {
  const libraryState: LibraryViewState = {
    tab: "library",
    loading: false,
    busy: false,
    error: null,
    packsError: null,
    skills: [],
    curator: null,
    selected: null,
    packs: [],
    notice: null,
  };
  const graphState: GraphMemoryViewState = {
    tab: "graph",
    loading: false,
    busy: false,
    error: null,
    graph: null,
    memorySummary: null,
    searchResult: null,
    forgetReceipt: null,
    notice: null,
  };
  const adminState: ConnectAdminState = {
    tab: "access",
    loading: false,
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
  const advancedState: AdvancedState = {
    tab: "analytics",
    loading: false,
    busy: false,
    error: null,
    result: null,
    earlyWarning: null,
    queue: null,
    documentResult: null,
    conversations: null,
    inboxMessage: null,
    regions: null,
    dialects: null,
    regulators: null,
    residency: null,
    localStatus: null,
  };

  it("renders Arabic RTL tablists with labelled tabs and selected state", () => {
    const lib = renderToStaticMarkup(
      createElement(LibraryView, {
        state: libraryState,
        locale: "ar",
        onTab: () => undefined,
        onRefresh: () => undefined,
        onOpen: () => undefined,
        onDraft: () => undefined,
        onPromote: () => undefined,
        onRollback: () => undefined,
        onImportPack: () => undefined,
        onCloseSkill: () => undefined,
      }),
    );
    expect(lib).toContain('lang="ar"');
    expect(lib).toContain('dir="rtl"');
    expect(lib).toContain('role="tablist"');
    expect(lib).toContain('role="tab"');
    expect(lib).toContain('aria-selected="true"');
    expect(visible(lib)).toContain("المكتبة");

    const graph = renderToStaticMarkup(
      createElement(GraphMemoryView, {
        state: graphState,
        locale: "ar",
        onTab: () => undefined,
        onRefresh: () => undefined,
        onGraphQuery: () => undefined,
        onMemorySearch: () => undefined,
        onForget: () => undefined,
      }),
    );
    expect(graph).toContain('dir="rtl"');
    expect(graph).toContain('role="tablist"');

    const admin = renderToStaticMarkup(
      createElement(ConnectAdminView, {
        state: adminState,
        locale: "ar",
        onTab: () => undefined,
        onRefresh: () => undefined,
        onRetention: () => undefined,
        onFeatureFlag: () => undefined,
        onKillSwitch: () => undefined,
      }),
    );
    expect(admin).toContain('dir="rtl"');
    expect(admin).toContain('role="tablist"');

    const advanced = renderToStaticMarkup(
      createElement(AdvancedView, {
        state: advancedState,
        locale: "ar",
        onTab: () => undefined,
        onRefresh: () => undefined,
        onForecast: () => undefined,
        onFairness: () => undefined,
        onMockInspection: () => undefined,
        onBriefing: () => undefined,
        onUploadDocument: () => undefined,
        onStageReply: () => undefined,
        onEvaluate: () => undefined,
      }),
    );
    expect(advanced).toContain('dir="rtl"');
    expect(advanced).toContain('role="tablist"');
  });

  it("renders labelled headings, forms and plain-language errors without bare codes", () => {
    const lib = renderToStaticMarkup(
      createElement(LibraryView, {
        state: {
          ...libraryState,
          error: new LibraryApiError("TENANT_DENIED", 403, true),
        },
        locale: "en",
        onTab: () => undefined,
        onRefresh: () => undefined,
        onOpen: () => undefined,
        onDraft: () => undefined,
        onPromote: () => undefined,
        onRollback: () => undefined,
        onImportPack: () => undefined,
        onCloseSkill: () => undefined,
      }),
    );
    expect(lib).toContain('aria-labelledby="alan-library-title"');
    expect(lib).toContain("<h1");
    expect(lib).toContain("<label");
    expect(lib).toContain('role="alert"');
    expect(lib).toContain('data-refusal-code="TENANT_DENIED"');
    expect(visible(lib)).toContain("belongs to a different school or group");
    expect(visible(lib)).not.toContain("TENANT_DENIED");
  });
});
