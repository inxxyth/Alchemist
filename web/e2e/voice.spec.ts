import { expect, test, type Page } from "@playwright/test";

// Voice remains available but is revealed from the agent composer. Text is
// always present, voice never approves, and the live stack is still fixture /
// BLOCKED in the local build.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function openThread(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  const composer = page.getByTestId("agent-composer");
  await composer.getByRole("textbox").fill("How many students are in Grade 9?");
  await composer.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByRole("log", { name: "Conversation transcript" }))
    .toBeVisible();
}

test("voice is revealed from the composer and text still works", async ({ page }) => {
  await openThread(page);
  const composer = page.getByTestId("agent-composer");
  await composer.getByRole("button", { name: "Voice", exact: true }).click();
  await expect(page.getByTestId("alan-voice-button")).toBeVisible();
  await expect(page.getByTestId("alan-voice-status")).toContainText("Voice: Idle.");
  await expect(composer.getByRole("textbox")).toBeEnabled();
  await expect(
    page.getByRole("button", { name: /approve|execute/i }),
  ).toHaveCount(0);
});

test("voice consent is explicit and can be declined", async ({ page }) => {
  await openThread(page);
  await page
    .getByTestId("agent-composer")
    .getByRole("button", { name: "Voice", exact: true })
    .click();
  await page.getByTestId("alan-voice-mode-hands-free").click();
  await expect(page.getByTestId("alan-voice-consent")).toBeVisible();
  await page.getByTestId("alan-voice-deny").click();
  await expect(page.getByTestId("alan-voice-consent")).toHaveCount(0);
});
