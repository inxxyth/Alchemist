import { expect, test, type Page } from "@playwright/test";

// Alan Brain v2.1 Phase 4 — the agent workspace.
//
// A broad goal dispatches bounded specialists. The browser is the proof that
// the plan card, specialist activity, Simple/Expert toggle and follow-ups are
// readable, and that the surface still has no approve/send control.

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
  await expect(
    page.getByRole("link", { name: "Alan", exact: true }),
  ).toBeVisible();
}

async function openAlanTab(page: Page): Promise<void> {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await expect(page.getByTestId("alan-composer")).toBeVisible();
}

test("a broad brief shows a plan, specialists and an expert trace", async ({
  page,
}) => {
  await signIn(page);
  const errors = collectConsoleErrors(page);
  await openAlanTab(page);
  await page
    .getByRole("button", { name: "New conversation", exact: true })
    .click();

  await page.locator("#alan-composer-input").fill(
    "Prepare the leadership brief for tomorrow across attendance, clinic and staffing.",
  );
  await page.locator("#alan-composer-input").press("Control+Enter");

  await expect(page.getByTestId("alan-plan")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByTestId("alan-subagents")).toBeVisible({
    timeout: 60_000,
  });
  const specialists = page.getByTestId("alan-subagents");
  await expect(specialists).toContainText("data");
  await expect(specialists).toContainText("clinic");
  await expect(specialists).toContainText("ops");

  // Simple is the default; Expert opens the persisted tool trace.
  await expect(page.getByTestId("alan-plan-trace")).toHaveCount(0);
  await page.getByRole("button", { name: "Expert", exact: true }).click();
  await expect(page.getByTestId("alan-plan-trace")).toBeVisible();
  await expect(page.getByTestId("alan-plan-trace")).toContainText("SUBAGENT");
  await page.getByRole("button", { name: "Simple", exact: true }).click();

  // Follow-ups are deterministic prompts, not model output.
  await expect(page.getByTestId("alan-followups")).toBeVisible();

  // No approval or execution control exists in the conversation surface.
  // (The composer's "Send" button sends a message to Alan, not an external
  // notice; the external send path stays on the approvals page.)
  await expect(
    page.getByRole("button", { name: /approve|execute|send notice|send email/i }),
  ).toHaveCount(0);

  expect(errors.filter((text) => !text.includes("favicon"))).toEqual([]);
});
