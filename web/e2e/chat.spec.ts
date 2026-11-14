import { expect, test, type Page } from "@playwright/test";

// ALAN-1 Day 2 gate: ask a question in the plugin and read a cited answer or a
// typed refusal — never a bare paragraph. The browser is the proof that the
// evidence rail renders a clause id and the loaded `policy_pack_version`.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

function collectConsoleErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
}

async function openAlanTab(page: Page): Promise<void> {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await expect(page.getByTestId("alan-composer")).toBeVisible();
}

async function newThread(page: Page): Promise<void> {
  const newButton = page.getByRole("button", { name: "New conversation" });
  await expect(newButton).toBeVisible();
  await newButton.click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "No messages yet.",
  );
}

async function ask(page: Page, question: string): Promise<void> {
  await page.locator("#alan-composer-input").fill(question);
  await page.locator("#alan-composer-input").press("Control+Enter");
}

function lastAnswer(page: Page) {
  return page.getByTestId("alan-message").last();
}

test("a roster question cites its rows and the loaded pack version", async ({
  page,
}) => {
  await signIn(page);
  const errors = collectConsoleErrors(page);
  await openAlanTab(page);
  await newThread(page);

  await ask(page, "How many students are in Grade 7?");

  const answer = lastAnswer(page);
  await expect(answer).toBeVisible();
  // Either a cited roster answer or a typed refusal is acceptable; a bare
  // paragraph with no evidence is not.
  const refusal = answer.getByTestId("alan-refusal");
  const rail = page.getByTestId("alan-evidence");
  await expect(async () => {
    const refused = await refusal.isVisible();
    const evidenced = await rail.isVisible();
    expect(refused || evidenced).toBe(true);
  }).toPass();

  // The evidence rail always names the pack that grounded the answer.
  await expect(rail).toContainText("pack sha256:");
  if (!(await refusal.isVisible())) {
    await expect(rail).toContainText("students");
  }

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});

test("a policy question shows a clause id and the pack version", async ({
  page,
}) => {
  await signIn(page);
  const errors = collectConsoleErrors(page);
  await openAlanTab(page);
  await newThread(page);

  await ask(page, "What does policy say about staged attendance warnings?");

  const answer = lastAnswer(page);
  await expect(answer).toBeVisible();
  const rail = page.getByTestId("alan-evidence");
  await expect(rail).toContainText("Clause");
  await expect(rail).toContainText("pack sha256:");

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});

test("an unanswerable question renders a NO_EVIDENCE card", async ({ page }) => {
  await signIn(page);
  const errors = collectConsoleErrors(page);
  await openAlanTab(page);
  await newThread(page);

  await ask(page, "who won the world cup");

  const refusal = lastAnswer(page).getByTestId("alan-refusal");
  await expect(refusal).toBeVisible();
  await expect(refusal).toContainText("NO_EVIDENCE");

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});

test("the keyboard path opens a thread, sends and reads the answer", async ({
  page,
}) => {
  await signIn(page);
  await openAlanTab(page);

  // Switch tabs with the keyboard only, then return to Alan.
  await page.getByRole("tab", { name: "Overview" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await page.getByRole("tab", { name: "Alan", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("alan-composer")).toBeVisible();

  // Tab to the conversation list, open a new thread by keyboard.
  const newButton = page.getByRole("button", { name: "New conversation" });
  await expect(newButton).toBeVisible();
  await newButton.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "No messages yet.",
  );

  await page.locator("#alan-composer-input").focus();
  await page.keyboard.type("How many students are in Grade 7?");
  await page.keyboard.press("Control+Enter");

  await expect(page.getByTestId("alan-message")).toHaveCount(2);
  await expect(page.getByTestId("alan-transcript")).toHaveAttribute(
    "role",
    "log",
  );
  await expect(page.getByTestId("alan-status")).toContainText(
    /Running|Answered|Refused|Ready/,
  );
});
