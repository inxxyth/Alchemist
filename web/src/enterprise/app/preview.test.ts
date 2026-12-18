import { describe, expect, it } from "vitest";

import reviewMain from "../review/main.tsx?raw";
import { ENTERPRISE_API_PREFIX } from "../api/client";
import { DEFAULT_ENTERPRISE_FLAGS, ENTERPRISE_FEATURE_FLAGS } from "../features";
import appHtml from "../../../enterprise-app.html?raw";
import reviewHtml from "../../../enterprise-review.html?raw";
import viteConfig from "../../../vite.config.ts?raw";
import iconSvg from "../../../public/icon.svg?raw";
import manifestRaw from "../../../public/manifest.webmanifest?raw";
import serviceWorker from "../../../public/service-worker.js?raw";

describe("P5.9 production shell keeps preview intact", () => {
  it("preserves the enterprise review preview entry and main", () => {
    expect(reviewHtml).toContain('id="root"');
    expect(reviewHtml).toContain("/src/enterprise/review/main.tsx");
    expect(reviewHtml).toContain("Alan — School assistant preview");
    expect(reviewMain).toContain("createRoot(root).render");
    expect(reviewMain).toContain("ReviewFixtures");
    expect(ENTERPRISE_API_PREFIX).toBe("/api/enterprise/v1");
  });

  it("keeps the vite config multi-entry with base, proxy and node test include", () => {
    expect(viteConfig).toContain('base: "./"');
    expect(viteConfig).toContain('environment: "node"');
    expect(viteConfig).toContain('include: ["src/**/*.test.ts"]');
    expect(viteConfig).toContain('"http://127.0.0.1:8000"');
    expect(viteConfig).toContain("rollupOptions");
    expect(viteConfig).toContain("review: \"enterprise-review.html\"");
    expect(viteConfig).toContain("app: \"enterprise-app.html\"");
    expect(viteConfig).toContain("enterprise-review.html");
  });

  it("adds the app html entry with manifest, icon and no external fonts", () => {
    expect(appHtml).toContain('id="root"');
    expect(appHtml).toContain("/src/enterprise/app/main.tsx");
    expect(appHtml).toContain('rel="manifest"');
    expect(appHtml).toContain("./manifest.webmanifest");
    expect(appHtml).toContain('rel="icon"');
    expect(appHtml).toContain("./icon.svg");
    expect(appHtml).toContain('lang="en"');
    expect(appHtml).toContain('dir="ltr"');
    expect(appHtml).toContain("<noscript>");
    expect(appHtml).not.toContain("https://");
    expect(appHtml).not.toContain("http://");
  });

  it("ships a valid synthetic-only web manifest and icon", () => {
    const manifest = JSON.parse(manifestRaw) as {
      name: string;
      short_name: string;
      start_url: string;
      display: string;
      background_color: string;
      theme_color: string;
      icons: { src: string; sizes: string; type: string; purpose?: string }[];
    };
    expect(manifest.name).toContain("Alan");
    expect(manifest.short_name).toBe("Alan");
    expect(manifest.start_url).toBe("./enterprise-app.html");
    expect(manifest.display).toBe("standalone");
    expect(manifest.background_color).toBe("#f5f2ea");
    expect(manifest.theme_color).toBe("#0e3a32");
    expect(manifest.icons).toHaveLength(1);
    expect(manifest.icons[0]).toMatchObject({
      src: "./icon.svg",
      sizes: "any",
      type: "image/svg+xml",
    });
    expect(manifestRaw).not.toMatch(/https?:\/\//);

    expect(iconSvg).toContain("<svg");
    expect(iconSvg).toContain('viewBox="0 0 64 64"');
    expect(iconSvg).toContain("<title>Alan</title>");
    expect(iconSvg).not.toContain("<script");
    expect(
      iconSvg.replace('xmlns="http://www.w3.org/2000/svg"', ""),
    ).not.toMatch(/https?:\/\//);
  });

  it("ships a versioned offline shell worker that never caches API calls", () => {
    expect(serviceWorker).toContain('CACHE_PREFIX = "alan-app-shell-"');
    expect(serviceWorker).toContain('CACHE_VERSION = "v1"');
    expect(serviceWorker).toContain('SHELL_URL = "./enterprise-app.html"');
    expect(serviceWorker).toContain("./manifest.webmanifest");
    expect(serviceWorker).toContain("./icon.svg");
    expect(serviceWorker).toContain("function isApiRequest(url)");
    expect(serviceWorker).toContain("if (isApiRequest(url)) return;");
    expect(serviceWorker).toContain(".keys()");
    expect(serviceWorker).not.toContain("localStorage");
    expect(serviceWorker).not.toContain("sessionStorage");
    expect(serviceWorker).not.toContain("console.");
    expect(serviceWorker).not.toContain("assertion");
    expect(serviceWorker).not.toMatch(/https?:\/\//);
  });

  it("keeps enterprise feature flags off by default and aligned with surfaces", () => {
    expect(Object.values(ENTERPRISE_FEATURE_FLAGS)).toEqual([
      "enterprise.today.v1",
      "enterprise.ask_work.v1",
      "enterprise.investigation_canvas.v1",
      "enterprise.skills.v1",
    ]);
    for (const flag of Object.values(ENTERPRISE_FEATURE_FLAGS)) {
      expect(DEFAULT_ENTERPRISE_FLAGS[flag]).toBe(false);
    }
  });
});
