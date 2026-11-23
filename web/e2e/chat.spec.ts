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
  const newButton = page.getByRole("button", { name: "New conversation", exact: true });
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
    // A counted answer is a metric block, not a number buried in prose.
    const metric = answer.getByTestId("alan-block-metric");
    await expect(metric).toBeVisible();
    await expect(metric).toContainText("students");
  }

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});

test("a policy question shows a clause block, a clause id and the pack version", async ({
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

  // The clause is a typed block with its id and the loaded pack version.
  const clause = answer.getByTestId("alan-block-clause");
  await expect(clause).toBeVisible();
  await expect(clause).toContainText("Clause ");
  await expect(clause).toContainText("pack sha256:");

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});

test("an attendance question renders a captioned table block", async ({
  page,
}) => {
  await signIn(page);
  const errors = collectConsoleErrors(page);
  await openAlanTab(page);
  await newThread(page);

  // The deterministic slash route: measured absences, never a guess.
  await ask(page, "/attendance 7");

  const answer = lastAnswer(page);
  const table = answer.getByTestId("alan-block-table");
  await expect(table).toBeVisible();
  // A table is only usable with its caption, its column headers and a row
  // header per row.
  await expect(table.locator("caption")).not.toBeEmpty();
  await expect(table.locator('th[scope="col"]')).toHaveCount(2);
  await expect(table.locator('tbody th[scope="row"]').first()).toBeVisible();

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});

test("the answer blocks fit a 360 px embedded panel", async ({ page }) => {
  await signIn(page);
  await openAlanTab(page);
  await newThread(page);

  // 360 px is the embedded-panel floor. Resize after the nav so the check is
  // about the transcript, not the Workbench chrome.
  await page.setViewportSize({ width: 360, height: 800 });
  await ask(page, "/attendance 7");

  const answer = lastAnswer(page);
  await expect(answer.getByTestId("alan-block-table")).toBeVisible();

  // The table scrolls inside its card; the page itself must not scroll
  // sideways.
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1);
});

test("an unanswerable question renders a NO_EVIDENCE card and no blocks", async ({
  page,
}) => {
  await signIn(page);
  const errors = collectConsoleErrors(page);
  await openAlanTab(page);
  await newThread(page);

  await ask(page, "who won the world cup");

  const answer = lastAnswer(page);
  const refusal = answer.getByTestId("alan-refusal");
  await expect(refusal).toBeVisible();
  await expect(refusal).toContainText("NO_EVIDENCE");

  // A refusal never carries a block: nothing to visualise, nothing to invent.
  await expect(answer.getByTestId("alan-block-metric")).toHaveCount(0);
  await expect(answer.getByTestId("alan-block-table")).toHaveCount(0);
  await expect(answer.getByTestId("alan-block-clause")).toHaveCount(0);
  await expect(answer.getByTestId("alan-block-graph")).toHaveCount(0);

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
  const newButton = page.getByRole("button", { name: "New conversation", exact: true });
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
