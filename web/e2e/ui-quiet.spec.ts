import { expect, test, type Page } from "@playwright/test";

// The agent home is the quiet default: no technical trace chrome, no code
// chips, and no horizontal scroll at the embedded 360 px floor.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

test("the home has one composer and no exposed tool trace", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await expect(page.getByTestId("agent-composer")).toHaveCount(1);
  await expect(page.locator("code")).toHaveCount(0);
  await expect(page.getByTestId("agent-threadline")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /approve|execute|send email|send notice/i }),
  ).toHaveCount(0);
});

test("the agent home fits 360 px", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await page.setViewportSize({ width: 360, height: 800 });
  await expect(page.getByTestId("agent-composer")).toBeVisible();
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);
});
