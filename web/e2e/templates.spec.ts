import { expect, test } from "@playwright/test";

// ALAN-1 Day 11 gate: the Settings → Templates surface creates versions,
// activates one, rolls back one step, returns to the shipped template, and
// shows an invalid upload's refusal by name.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

test.beforeEach(async ({ page }) => {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
});

test("template settings create, activate, roll back and reset", async ({ page }) => {
  const stamp = Date.now();
  const nameOne = `Alpha contract ${stamp}`;
  const nameTwo = `Beta contract ${stamp}`;

  await page.goto(`${API}/app/templates`);
  await expect(page.getByTestId("alan-template")).toBeVisible();

  await page.getByTestId("alan-template-name").fill(nameOne);
  await page.getByTestId("alan-template-spec").fill(
    "# Synthetic contract\n\n- One idea per section.",
  );
  await page.getByTestId("alan-template-create").click();

  const rowOne = page.getByTestId("alan-template-row").filter({ hasText: nameOne });
  await expect(rowOne).toHaveCount(1);
  await expect(rowOne).toContainText("Inactive");

  await page.getByTestId("alan-template-name").fill(nameTwo);
  await page.getByTestId("alan-template-spec").fill(
    "# Synthetic contract\n\n- One idea per section.\n- Add a bilingual caption.",
  );
  await page.getByTestId("alan-template-create").click();

  const rowTwo = page.getByTestId("alan-template-row").filter({ hasText: nameTwo });
  await expect(rowTwo).toHaveCount(1);

  await rowTwo.getByTestId("alan-template-activate").click();
  await expect(page.getByTestId("alan-template-source")).toContainText(
    "School template v",
  );
  await expect(rowTwo).toContainText("Active");

  await page.getByTestId("alan-template-rollback").click();
  await expect(rowOne).toContainText("Active");
  await expect(page.getByTestId("alan-template-source")).toContainText(
    "School template v",
  );

  await page.getByTestId("alan-template-reset").click();
  await expect(page.getByTestId("alan-template-source")).toContainText(
    "Shipped template",
  );
});

test("an invalid sample is refused by name in the settings page", async ({ page }) => {
  const name = `Hostile sample ${Date.now()}`;

  await page.goto(`${API}/app/templates`);
  await expect(page.getByTestId("alan-template")).toBeVisible();

  await page.getByTestId("alan-template-name").fill(name);
  await page.getByTestId("alan-template-spec").fill("# Hostile contract");
  await page.getByTestId("alan-template-sample").setInputFiles({
    name: "hostile.xlsm",
    mimeType: "application/octet-stream",
    buffer: Buffer.from("synthetic"),
  });
  await expect(page.getByTestId("alan-template-sample-name")).toContainText(
    "hostile.xlsm",
  );
  await page.getByTestId("alan-template-create").click();

  const error = page.getByTestId("alan-template-error");
  await expect(error).toBeVisible();
  await expect(error).toContainText("hostile.xlsm");
  await expect(error).toContainText("macro-enabled");
  await expect(
    page.getByTestId("alan-template-row").filter({ hasText: name }),
  ).toHaveCount(0);
});
