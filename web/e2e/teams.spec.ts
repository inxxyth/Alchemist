import { expect, test, type Page } from "@playwright/test";

// ALAN-1 Day 16 gate (UI half): the Teams staged-message card and the meeting
// brief card render their real state, never claim something was sent, and offer
// no send, approve or join control. The brief never records and never
// transcribes. Both cards mirror under Arabic.
//
// The staged/send transition itself is pinned at the data layer by
// test_alan_teams.py (one approval, zero outbox, one outbox row on approval,
// revoked account blocks the send). This spec pins the read-only rendering.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
}

async function openOverview(page: Page): Promise<void> {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
}

test("the Teams cards are read-only and never claim a send", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await openOverview(page);

  // --- Staged messages -----------------------------------------------------
  const staged = page.getByTestId("alan-teams-staged");
  await expect(staged).toBeVisible();
  await expect(staged).toContainText("Microsoft Teams · staged messages");

  const stagedItems = staged.getByTestId("alan-teams-staged-item");
  if ((await stagedItems.count()) === 0) {
    await expect(staged).toContainText("No Teams message is staged.");
  } else {
    await expect(staged).toContainText("Nothing sent yet");
    await expect(stagedItems.first()).toContainText("Awaiting approval");
  }
  await expect(staged).not.toContainText("{count}");

  // --- Meeting brief -------------------------------------------------------
  const brief = page.getByTestId("alan-teams-brief");
  await expect(brief).toBeVisible();
  await expect(brief).toContainText("Meeting brief");
  await expect(brief).toContainText(
    "Read-only brief from your calendar. No live join, no recording, no transcript.",
  );
  // Either real events, an honest empty day, or the exact blocked reason.
  const blocked = brief.getByTestId("alan-teams-brief-blocked");
  const events = brief.getByTestId("alan-teams-brief-event");
  const hasBlocked = (await blocked.count()) > 0;
  const hasEvents = (await events.count()) > 0;
  expect(hasBlocked || hasEvents || (await brief.count()) > 0).toBe(true);
  if (!hasBlocked && !hasEvents) {
    await expect(brief).toContainText("No calendar events for this day.");
  }
  await expect(brief).toContainText(/related approval/);

  // --- The day's rule: no control that could send, approve or join ---------
  for (const card of [staged, brief]) {
    await expect(
      card.getByRole("button", { name: /send|approve|submit|join|record/i }),
    ).toHaveCount(0);
    await expect(
      card.getByRole("link", { name: /send|approve|submit|join|record/i }),
    ).toHaveCount(0);
    await expect(card.locator("form")).toHaveCount(0);
    await expect(card.locator("textarea")).toHaveCount(0);
    await expect(card.locator("input")).toHaveCount(0);
  }
});

test("the Teams cards mirror under Arabic", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await openOverview(page);

  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");

  const staged = page.getByTestId("alan-teams-staged");
  await expect(staged).toBeVisible();
  await expect(staged).toContainText("Microsoft Teams · الرسائل المجهزة");

  const brief = page.getByTestId("alan-teams-brief");
  await expect(brief).toBeVisible();
  await expect(brief).toContainText("ملخص الاجتماع");

  await expect(
    staged.getByRole("button", { name: /إرسال|اعتماد|انضمام|تسجيل/ }),
  ).toHaveCount(0);

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});

test("the notes card proposes and never assigns", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await openOverview(page);

  const notes = page.getByTestId("alan-teams-notes");
  await expect(notes).toBeVisible();
  await expect(notes).toContainText("Notes from a shared transcript");

  // No control that could send, approve or assign.
  await expect(
    notes.getByRole("button", { name: /send|approve|assign|submit/i }),
  ).toHaveCount(0);

  await notes.getByTestId("alan-teams-transcript").fill(
    "Decision: the synthetic trip is approved.\n" +
      "Action: the coordinator will send the consent form by Friday.\n",
  );
  await notes.getByRole("button", { name: "Read transcript" }).click();

  await expect(notes.getByTestId("alan-teams-proposal").first()).toBeVisible();
  await expect(notes.getByTestId("alan-teams-notes-count")).toContainText(
    "proposal",
  );
  await expect(notes).toContainText("Nothing is stored, sent or assigned.");

  // Still no send/approve control after parsing.
  await expect(
    notes.getByRole("button", { name: /send|approve|assign/i }),
  ).toHaveCount(0);

  // The brief cites both sources. Wait for the read-only brief request to
  // settle; the notes parse can finish before the overview cards do.
  const brief = page.getByTestId("alan-teams-brief");
  const evidence = brief.getByTestId("alan-teams-evidence-row");
  await expect(evidence.first()).toBeVisible({ timeout: 20_000 });
  expect(await evidence.count()).toBeGreaterThanOrEqual(2);
});
