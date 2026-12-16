import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// ALAN-1 Day 24 — plugin first paint and responsive proof.
//
// The spec measures the time from a full navigation to `/app/plugin` until
// the plugin shell is visible, at the stage laptop (1440×900) and iPad
// (1024×768), and proves there is no horizontal scroll at 360 px.  It writes
// only synthetic timings; no token, key or student record is captured.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EVIDENCE_DIR =
  process.env.MSOE_EVIDENCE_DIR ?? path.resolve(HERE, "../../evidence/alan");

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

async function measurePaint(page: Page, width: number, height: number) {
  await page.setViewportSize({ width, height });
  const started = Date.now();
  await page.goto(`${API}/app/plugin`);
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
  const firstPaintMs = Date.now() - started;
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  return { width, height, first_paint_ms: firstPaintMs, overflow_px: overflow };
}

test("plugin first paint and responsive widths", async ({ page }) => {
  await signIn(page);
  const desktop = await measurePaint(page, 1440, 900);
  const ipad = await measurePaint(page, 1024, 768);
  const narrow = await measurePaint(page, 360, 800);

  // An honest measurement: a real browser render, not a synthetic constant.
  expect(desktop.first_paint_ms).toBeGreaterThan(0);
  expect(ipad.first_paint_ms).toBeGreaterThan(0);
  expect(narrow.first_paint_ms).toBeGreaterThan(0);
  expect(desktop.overflow_px).toBeLessThanOrEqual(0);
  expect(ipad.overflow_px).toBeLessThanOrEqual(0);
  expect(narrow.overflow_px).toBeLessThanOrEqual(0);

  mkdirSync(EVIDENCE_DIR, { recursive: true });
  writeFileSync(
    path.join(EVIDENCE_DIR, "day24-performance.json"),
    JSON.stringify(
      {
        status: "MEASURED",
        measured_at: new Date().toISOString(),
        base_url: API,
        desktop_1440x900: desktop,
        ipad_1024x768: ipad,
        narrow_360: narrow,
        command: "cd web && npx playwright test e2e/day24-performance.spec.ts",
        note: "Synthetic demo; no token, key or student record is captured.",
      },
      null,
      2,
    ),
    "utf-8",
  );
});
