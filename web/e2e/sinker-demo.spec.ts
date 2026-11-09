import { expect, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EVIDENCE =
  process.env.MSOE_EVIDENCE_DIR ?? path.resolve(HERE, "../../evidence/g7");

const PORTAL_GOAL =
  "Fill the ADEK eSIS attendance excusal form in the portal for the top Grade 7 case.";

test("sinker demo: staged portal approval fills the mock form, save stays disabled", async ({
  page,
  request,
}) => {
  mkdirSync(EVIDENCE, { recursive: true });
  const auth = { "X-API-Key": API_KEY, Connection: "close" };

  // 1. The SPA served by the API, signed in with the demo service key.
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Portal sinker", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Portal sinker" })).toBeVisible();
  await expect(page.getByTestId("sinker-offline")).toContainText("100% offline");

  // 2. The agent runs the real loop and stages a portal approval; the
  //    split-screen shows the staged approval next to the mock form.
  await page.getByTestId("sinker-goal").fill(PORTAL_GOAL);
  await page.getByTestId("sinker-run").click();
  await expect(page.getByTestId("sinker-approval")).toBeVisible({
    timeout: 20_000,
  });
  const approvalHref = await page
    .getByTestId("sinker-approval-link")
    .getAttribute("href");
  const approvalId = String(approvalHref ?? "").split("#")[1] ?? "";
  expect(approvalId).toMatch(/^ACT-/);

  // The mock form fills field by field in fixture DOM order.
  await expect(page.getByTestId("sinker-fields")).toContainText(
    "Attendance Date",
  );
  await expect(
    page.locator('[data-testid^="sinker-field-"][data-state="filled"]').last(),
  ).toBeVisible();
  const summary = await page
    .getByTestId("sinker-fields-summary")
    .textContent();
  expect(summary).toContain("fields resolved");
  expect(summary).not.toContain("unresolved");

  // Save stays disabled and labelled so on stage.
  await expect(page.getByTestId("sinker-save")).toBeDisabled();
  await expect(page.getByTestId("sinker-save-label")).toContainText(
    "Save disabled",
  );
  await page.screenshot({
    path: path.join(EVIDENCE, "sinker.png"),
    fullPage: true,
  });

  // 3. Zero unapproved writes: no outbox row exists for this action yet.
  const outbox = await request.get(`${API}/api/v1/outbox`, {
    headers: auth,
  });
  expect(outbox.ok()).toBeTruthy();
  const outboxBody = await outbox.json();
  const rows = (outboxBody.outbox ?? []).filter(
    (row: Record<string, any>) => row.action_id === approvalId,
  );
  expect(rows).toHaveLength(0);

  // 4. The staged approval is re-readable and still PENDING, save untouched.
  const approval = await request.get(
    `${API}/api/v1/approvals/${approvalId}`,
    { headers: auth },
  );
  expect(approval.ok()).toBeTruthy();
  const approvalBody = await approval.json();
  expect(approvalBody.status).toBe("PENDING_HUMAN_APPROVAL");
  expect(approvalBody.payload.portal_target).toBe("adek_esis");
  expect(approvalBody.payload._save_clicked).toBe(false);

  writeFileSync(
    path.join(EVIDENCE, "sinker-result.json"),
    JSON.stringify(
      {
        verified_at: new Date().toISOString(),
        approval_id: approvalId,
        portal_target: "adek_esis",
        fields: String(summary ?? ""),
        save_clicked: false,
        outbox_rows_for_action: rows.length,
        offline: "MSOE_LLM_EXTERNAL=off",
      },
      null,
      2,
    ) + "\n",
  );
});
