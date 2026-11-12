import { expect, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EVIDENCE =
  process.env.MSOE_EVIDENCE_DIR ?? path.resolve(HERE, "../../evidence/grading");
const AUTH = { "X-API-Key": API_KEY, Connection: "close" };

async function post(request: any, pathName: string, data: Record<string, unknown> = {}) {
  return request.post(`${API}${pathName}`, { headers: AUTH, data });
}

test("grading demo: evidence, moderation, publish approval, analytics", async ({
  page,
  request,
}) => {
  mkdirSync(EVIDENCE, { recursive: true });

  // 1. Resolve the seeded assessment and its synthetic submissions.
  const assessmentsResponse = await request.get(
    `${API}/api/v1/grading/assessments?subject=Physics`,
    { headers: AUTH },
  );
  expect(assessmentsResponse.ok()).toBeTruthy();
  const assessments = (await assessmentsResponse.json()).assessments;
  const assessment = assessments.find((row: any) =>
    String(row.title).includes("IGCSE Physics"),
  );
  expect(assessment, "seeded grading assessment").toBeTruthy();
  const detailResponse = await request.get(
    `${API}/api/v1/grading/assessments/${assessment.assessment_id}`,
    { headers: AUTH },
  );
  expect(detailResponse.ok()).toBeTruthy();
  const submissions = (await detailResponse.json()).submissions;
  const exact = submissions.find(
    (row: any) => row.external_submission_id === "GRADING-DEMO-001",
  );
  const low = submissions.find(
    (row: any) => row.external_submission_id === "GRADING-DEMO-004",
  );
  const scan = submissions.find(
    (row: any) => row.external_submission_id === "GRADING-DEMO-005",
  );
  expect(exact && low && scan, "five seeded demo submissions").toBeTruthy();

  // 2. The SPA and the grading desk.
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Grading desk", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Grading desk" })).toBeVisible();
  await page.getByRole("button", { name: /IGCSE Physics/ }).first().click();
  await expect(page.getByTestId("grading-assessment-detail")).toContainText(
    "IGCSE Physics — Forces",
  );

  // 3. Grade the exact-answer submission through the UI. The objective
  //    evidence is deterministic: MCQ + numeric + short answer at 100%.
  await page
    .getByRole("button", { name: `Open submission ${exact.submission_id}` })
    .click();
  await expect(page.getByTestId("grading-submission")).toContainText(
    `Submission ${exact.submission_id}`,
  );
  await page.getByRole("button", { name: "Grade", exact: true }).click();
  await expect(page.getByText(/Graded:/)).toBeVisible({ timeout: 30_000 });
  const exactCard = page.getByTestId("grading-answer").first();
  await expect(exactCard).toContainText("100% confidence");
  await expect(exactCard).toContainText("1 / 1");
  await page.screenshot({
    path: path.join(EVIDENCE, "grading-exact-evidence.png"),
    fullPage: true,
  });

  // 4. Grade the remaining submissions through the same API endpoint so the
  //    moderation queue is populated, then refresh the desk.
  for (const submission of submissions) {
    const graded = await post(
      request,
      `/api/v1/grading/submissions/${submission.submission_id}/grade`,
    );
    expect(graded.ok()).toBeTruthy();
  }
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(page.getByTestId("grading-queue")).toContainText(
    `Submission ${low.submission_id}`,
    { timeout: 30_000 },
  );
  await page.screenshot({
    path: path.join(EVIDENCE, "grading-queue.png"),
    fullPage: true,
  });

  // 5. The low-confidence essay shows evidence, confidence and review reasons.
  await page
    .getByTestId("grading-queue")
    .getByRole("button", { name: new RegExp(`Submission ${low.submission_id}`) })
    .click();
  const essayCard = page
    .getByTestId("grading-answer")
    .filter({ hasText: "Evaluate the forces" });
  await expect(essayCard).toContainText(/confidence/);
  await expect(essayCard).toContainText("Low confidence");
  await page.screenshot({
    path: path.join(EVIDENCE, "grading-essay-review.png"),
    fullPage: true,
  });

  // 6. The untranscribed scan is never given an invented mark.
  await page
    .getByTestId("grading-queue")
    .getByRole("button", { name: new RegExp(`Submission ${scan.submission_id}`) })
    .click();
  const scanCard = page
    .getByTestId("grading-answer")
    .filter({ hasText: "Explain how temperature" });
  await expect(scanCard).toContainText("No transcript");
  await expect(scanCard).toContainText("— / 3");
  await page.screenshot({
    path: path.join(EVIDENCE, "grading-scan-queue.png"),
    fullPage: true,
  });

  // 7. Reopen the low-confidence submission and moderate the two reviewed
  //    answers with a reason. ACCEPT keeps the machine mark but clears the
  //    review flag; the recalculation makes the submission publishable.
  await page
    .getByTestId("grading-queue")
    .getByRole("button", { name: new RegExp(`Submission ${low.submission_id}`) })
    .click();
  // Let the submission detail settle after the queue click before typing into
  // the controlled review form (a late load must not remount the fields).
  await page.waitForTimeout(500);
  for (const prompt of ["Explain how temperature", "Evaluate the forces"]) {
    const card = page.getByTestId("grading-answer").filter({ hasText: prompt });
    const form = card.locator('form[data-testid="grading-review"]');
    await form.locator('select[name="decision"]').selectOption("ACCEPT");
    await form.locator('input[name="reason"]').click();
    await form.locator('input[name="reason"]').pressSequentially(
      "Moderated against the mark scheme.",
      { delay: 2 },
    );
    await form.locator('button[type="submit"]').click();
    await expect(page.getByText(/Review recorded/)).toBeVisible({ timeout: 30_000 });
  }
  const publishButton = page.getByTestId("grading-publish");
  await expect(publishButton).toBeEnabled({ timeout: 30_000 });
  await publishButton.click();
  await expect(page.getByText(/Publish staged for approval/)).toBeVisible({
    timeout: 30_000,
  });
  const approvalLink = page.getByTestId("grading-approval-link");
  await expect(approvalLink).toBeVisible({ timeout: 30_000 });
  const approvalHref = await approvalLink.getAttribute("href");
  const approvalId = String(approvalHref ?? "").split("#")[1] ?? "";
  expect(approvalId).toMatch(/^ACT-/);
  await page.screenshot({
    path: path.join(EVIDENCE, "grading-publish-staged.png"),
    fullPage: true,
  });

  // 8. Approve through the real Approvals screen.
  await approvalLink.click();
  await expect(page.getByRole("heading", { name: "Approval inbox" })).toBeVisible();
  const approvalRow = page.locator(`#${approvalId}`);
  await expect(approvalRow).toBeVisible({ timeout: 30_000 });
  await approvalRow.getByRole("button", { name: "Approve" }).first().click();
  await expect(page.getByText(/Write executed/)).toBeVisible({ timeout: 60_000 });

  // 9. Back on the grading desk: PUBLISHED, one aggregate gradebook row and
  //    the analytics panel. The row's source is the engine's own source.
  await page.getByRole("link", { name: "Grading desk", exact: true }).click();
  await page.getByRole("button", { name: /IGCSE Physics/ }).first().click();
  await page.getByRole("button", { name: "Refresh" }).click();
  await page
    .getByRole("button", { name: `Open submission ${low.submission_id}` })
    .click();
  await expect(page.getByTestId("grading-submission")).toContainText("PUBLISHED");
  await expect(page.getByTestId("grading-submission")).toContainText(
    "source alchemist_grading",
  );
  await expect(page.getByTestId("grading-analytics")).toBeVisible();

  const publishedResponse = await request.get(
    `${API}/api/v1/grading/submissions/${low.submission_id}`,
    { headers: AUTH },
  );
  expect(publishedResponse.ok()).toBeTruthy();
  const published = (await publishedResponse.json()).submission;
  expect(published.status).toBe("PUBLISHED");
  expect(published.grade_submission?.source_system).toBe("alchemist_grading");
  expect(published.grade_submission?.submission_id).toBeTruthy();

  const analyticsResponse = await request.get(
    `${API}/api/v1/grading/analytics?assessment_id=${assessment.assessment_id}`,
    { headers: AUTH },
  );
  expect(analyticsResponse.ok()).toBeTruthy();
  const analytics = await analyticsResponse.json();
  expect(analytics.no_student_identifiers).toBe(true);
  expect(analytics.submission_counts.PUBLISHED).toBeGreaterThanOrEqual(1);
  expect(JSON.stringify(analytics)).not.toContain("Amina");

  await page.screenshot({
    path: path.join(EVIDENCE, "grading-analytics.png"),
    fullPage: true,
  });
  writeFileSync(
    path.join(EVIDENCE, "grading-result.json"),
    JSON.stringify(
      {
        assessment_id: assessment.assessment_id,
        submission_ids: submissions.map((row: any) => row.submission_id),
        exact_submission_id: exact.submission_id,
        low_confidence_submission_id: low.submission_id,
        scan_submission_id: scan.submission_id,
        approval_id: approvalId,
        gradebook_submission_id: published.grade_submission?.submission_id,
        gradebook_source: published.grade_submission?.source_system,
        published_status: published.status,
        analytics_submission_counts: analytics.submission_counts,
        offline: true,
      },
      null,
      2,
    ),
  );
});
