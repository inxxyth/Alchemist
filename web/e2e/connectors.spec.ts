import { expect, test, type Page } from "@playwright/test";

// ALAN-1 Day 14 gate: one staff member connects their own Gmail, the health
// tile and inbox card show that person's account, revoke blocks the read, and
// no connector surface offers a send, draft, approve or submit control.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
}

function connectorRow(page: Page, connector: string) {
  return page.locator(
    `[data-testid="alan-connector-row"][data-connector="${connector}"]`,
  );
}

test("connect, read the inbox, revoke, and verify the read is blocked", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);

  await page.getByRole("link", { name: "Connectors", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/connectors$/);
  await expect(page.getByTestId("alan-connectors")).toBeVisible();
  await expect(page.getByTestId("alan-connector-row")).toHaveCount(3);

  const gmail = connectorRow(page, "gmail");
  await expect(gmail).toBeVisible();
  await expect(gmail).toContainText("Gmail");
  await expect(gmail).toContainText("gmail.readonly");

  // No send/draft/approve control exists on this surface.
  await expect(
    page.getByRole("button", { name: /send|draft|approve|submit/i }),
  ).toHaveCount(0);

  // Connect this person's own Gmail.  Without a Composio session the adapter
  // serves the synthetic fixture and says so, rather than pretending it is live.
  await gmail.getByTestId("alan-connector-connect").click();
  await expect(gmail).toContainText("Fixture (synthetic)", { timeout: 20_000 });
  await expect(gmail.getByTestId("alan-connector-revoke")).toBeVisible();
  await expect(gmail).toContainText("Your account");

  // Overview: the health tile and the inbox card agree with the person.
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
  const health = page.getByTestId("alan-connector-health");
  await expect(health).toBeVisible();
  await expect(
    health.locator('[data-testid="alan-connector-health-row"]').filter({
      hasText: "Gmail",
    }),
  ).toContainText("Fixture (synthetic)");

  const inbox = page.getByTestId("alan-inbox");
  await expect(inbox).toBeVisible();
  await expect(inbox.getByTestId("alan-inbox-item")).toHaveCount(3);
  await expect(inbox.getByTestId("alan-inbox-item").first()).toContainText(
    "Synthetic",
  );
  // The API scrubs the fixture: no address or phone reaches the card.
  await expect(inbox).not.toContainText("@");
  await expect(inbox).not.toContainText("+971");

  // Revoke: the same person can no longer read the inbox.
  await page.getByRole("link", { name: "Connectors", exact: true }).click();
  await expect(page.getByTestId("alan-connector-row")).toHaveCount(3);
  const gmailAgain = connectorRow(page, "gmail");
  await gmailAgain.getByTestId("alan-connector-revoke").click();
  await expect(gmailAgain).toContainText("Blocked", { timeout: 20_000 });
  await expect(gmailAgain.getByTestId("alan-connector-revoke")).toHaveCount(0);

  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page.getByTestId("alan-inbox-blocked")).toContainText(
    "Connect Gmail to read your own inbox.",
  );
  await expect(page.getByTestId("alan-inbox-item")).toHaveCount(0);
});
