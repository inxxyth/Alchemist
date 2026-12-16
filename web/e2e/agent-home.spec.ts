import { expect, test, type Page } from "@playwright/test";

// Agent-first Alan surface. The old tabbed Overview is intentionally gone;
// these checks cover the home composer, modes, drawers, no external action
// controls and the narrow/RTL constraints.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

async function openPlugin(page: Page): Promise<void> {
  await signIn(page);
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
}

test("agent home renders the composer and no external action control", async ({
  page,
}) => {
  await openPlugin(page);
  await expect(page.getByRole("main", { name: "Veylora agent home" })).toBeVisible();
  await expect(page.getByTestId("agent-composer")).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "How can I help you today?" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Chat", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByRole("button", { name: "Cowork", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Pulse" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Workbench" })).toBeVisible();
  // The proactive rail is a complementary surface, not another dashboard.
  await expect(
    page.getByRole("complementary", { name: "Things I've caught on to" }),
  ).toBeVisible();
  await expect(page.getByText(/clinic\.episode\.|grading\.submission\./)).toHaveCount(0);
  await expect(
    page
      .getByRole("main", { name: "Veylora agent home" })
      .getByRole("button", { name: /approve|execute|send email|send notice/i }),
  ).toHaveCount(0);
});

test("Pulse and Workbench open as drawers, not dashboards", async ({ page }) => {
  await openPlugin(page);
  await page.getByRole("button", { name: "Pulse" }).click();
  await expect(page.getByRole("dialog", { name: "Pulse" })).toBeVisible();
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByRole("button", { name: "Workbench" }).click();
  await expect(page.getByRole("dialog", { name: "Workbench" })).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Approvals" }).first()).toBeVisible();
});

test("home stays within 360 px and mirrors in Arabic", async ({ page }) => {
  await openPlugin(page);
  await page.setViewportSize({ width: 360, height: 800 });
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);
  // The rail stacks under the composer on a phone; its cards must still be
  // reachable, not collapsed by the flex layout.
  await expect(
    page.getByRole("complementary", { name: "Things I've caught on to" }),
  ).toBeVisible();
  await expect(page.locator(".alan-caught-card").first()).toBeVisible();

  await page.getByRole("button", { name: "Switch language" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("main", { name: "الصفحة الرئيسية لفيلورا" })).toBeVisible();
  await expect(page.getByTestId("agent-composer")).toBeVisible();
});
