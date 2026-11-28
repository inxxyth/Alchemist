import { expect, test, type Page } from "@playwright/test";

// Day 26 — the quiet default. Simple hides technical detail; Expert reveals
// it. The overview must fit 360 px without horizontal scroll, and no
// user-facing `<code>` chip should remain on the primary surfaces.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
}

test("Simple is the default, Expert reveals technical detail", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  const shell = page.locator(".shell");
  await expect(shell).toHaveAttribute("data-ui-mode", "simple");
  await expect(page.getByTestId("ui-mode-toggle")).toHaveAttribute(
    "aria-pressed",
    "false",
  );
  await expect(page.locator("code")).toHaveCount(0);

  await page.getByTestId("ui-mode-toggle").click();
  await expect(shell).toHaveAttribute("data-ui-mode", "expert");
  await expect(page.getByTestId("ui-mode-toggle")).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  await page.getByTestId("ui-mode-toggle").click();
  await expect(shell).toHaveAttribute("data-ui-mode", "simple");
});

test("Technical sections are folded in Simple and open in Expert", async ({
  page,
}) => {
  await signIn(page);
  await page.getByRole("link", { name: "Approvals", exact: true }).first().click();
  const details = page.getByTestId("approvals-audit");
  await expect(details).toBeVisible();
  await expect(details).not.toHaveAttribute("open", "");

  await page.getByTestId("ui-mode-toggle").click();
  await expect(details).toHaveAttribute("open", "");
});

test("the quiet overview never scrolls horizontally at 360 px", async ({
  page,
}) => {
  await signIn(page);
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await page.setViewportSize({ width: 360, height: 800 });
  await expect(page.getByTestId("alan-overview")).toBeVisible();
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);
});

const ROUTES = [
  "/app/",
  "/app/agent",
  "/app/plugin",
  "/app/chat",
  "/app/artifacts",
  "/app/attendance",
  "/app/clinic",
  "/app/compliance",
  "/app/grading",
  "/app/curriculum",
  "/app/substitutes",
  "/app/executive",
  "/app/sinker",
  "/app/approvals",
  "/app/audit",
  "/app/graph",
  "/app/templates",
  "/app/connectors",
];

test("every route fits a 360 px panel without page-level horizontal scroll", async ({
  page,
}) => {
  await signIn(page);
  await page.setViewportSize({ width: 360, height: 800 });
  for (const route of ROUTES) {
    await page.goto(`${API}${route}`);
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(
      overflow.scrollWidth,
      `${route} overflows at 360 px`,
    ).toBeLessThanOrEqual(overflow.clientWidth + 1);
  }
});
