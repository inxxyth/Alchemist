import { expect, test, type Page } from "@playwright/test";

// Cowork/thread workspace: the goal header, activity threadline and work-panel
// drawer replace the old plan-card/subagent/expert toggle surface.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

test("a goal opens the continuous workspace with a threadline", async ({ page }) => {
  await signIn(page);
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await page.getByRole("button", { name: "Cowork", exact: true }).click();
  await page
    .getByRole("textbox", { name: "How can I help you today?" })
    .fill("Prepare the Grade 9 leadership response. Do not send anything.");
  await page.getByRole("button", { name: "Send", exact: true }).click();

  await expect(page.getByRole("log", { name: "Conversation transcript" }))
    .toBeVisible();
  await expect(page.getByTestId("agent-threadline")).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByRole("button", { name: "Activity" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: /approve|execute|send email|send notice/i }),
  ).toHaveCount(0);
});

test("the work panel exposes activity, files and evidence as drawers", async ({
  page,
}) => {
  await signIn(page);
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await page
    .getByRole("textbox", { name: "How can I help you today?" })
    .fill("How many students are in Grade 8?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByRole("button", { name: "Activity" })).toBeVisible();
  await page.getByRole("button", { name: "Activity" }).click();
  const drawer = page.getByRole("dialog", { name: "Activity" });
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("tab", { name: "Activity" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(drawer.getByRole("tab", { name: "Files" })).toBeVisible();
  await expect(drawer.getByRole("tab", { name: "Evidence" })).toBeVisible();
});
