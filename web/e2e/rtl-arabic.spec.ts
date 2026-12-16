import { expect, test, type Page } from "@playwright/test";

// Agent-first RTL: the same shell mirrors in Arabic without horizontal scroll.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

async function openArabicAlan(page: Page): Promise<void> {
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await page.getByRole("button", { name: "Switch language" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("main", { name: "الصفحة الرئيسية لفيلورا" }))
    .toBeVisible();
}

test("Alan mirrors in Arabic and keeps the composer usable", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await openArabicAlan(page);
  await expect(page.getByTestId("agent-composer")).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
});

test("the Arabic agent home fits 360 px", async ({ page }) => {
  await signIn(page);
  await openArabicAlan(page);
  await page.setViewportSize({ width: 360, height: 800 });
  await expect(page.getByTestId("agent-composer")).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
});
