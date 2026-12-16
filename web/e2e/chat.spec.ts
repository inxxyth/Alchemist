import { expect, test, type Page } from "@playwright/test";

// Chat on the agent shell: one composer, one conversation, evidence in the
// work-panel drawer, and no external send/approve control.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

async function openChat(page: Page): Promise<void> {
  await signIn(page);
  await page.goto(`${API}/app/chat`);
  await expect(page.getByTestId("agent-composer")).toBeVisible();
}

async function ask(page: Page, question: string): Promise<void> {
  const composer = page.getByRole("textbox", {
    name: "How can I help you today?",
  });
  await composer.fill(question);
  await page.getByRole("button", { name: "Send", exact: true }).click();
}

test("a roster question returns a message with evidence or a typed refusal", async ({
  page,
}) => {
  await openChat(page);
  await ask(page, "How many students are in Grade 7?");

  const answer = page.getByTestId("alan-message").last();
  await expect(answer).toBeVisible({ timeout: 30_000 });
  const refusal = answer.getByTestId("alan-refusal");
  const evidenceButton = page.getByRole("button", { name: "Activity" });
  await expect(evidenceButton).toBeVisible();
  if (await refusal.isVisible()) {
    await expect(refusal).toContainText("I couldn't confirm");
    await expect(refusal).not.toContainText("NO_EVIDENCE");
    await expect(refusal).toContainText("What you can try");
  } else {
    await evidenceButton.click();
    await page.getByRole("tab", { name: "Evidence" }).click();
    await expect(page.getByTestId("alan-evidence")).toBeVisible();
  }
  await expect(
    page.getByRole("button", { name: /approve|execute|send email|send notice/i }),
  ).toHaveCount(0);
});

test("an unanswerable question is a typed refusal, never a bare paragraph", async ({
  page,
}) => {
  await openChat(page);
  await ask(page, "who won the world cup");
  const answer = page.getByTestId("alan-message").last();
  const refusal = answer.getByTestId("alan-refusal");
  await expect(refusal).toBeVisible({ timeout: 30_000 });
  await expect(refusal).not.toContainText("NO_EVIDENCE");
  await expect(refusal).toContainText("What you can try");
});

test("the agent surface survives 360 px without horizontal scroll", async ({
  page,
}) => {
  await openChat(page);
  await page.setViewportSize({ width: 360, height: 800 });
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);
});
