import { expect, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EVIDENCE =
  process.env.MSOE_EVIDENCE_DIR ?? path.resolve(HERE, "../../evidence/clinic");

type Student = { student_id: number; first_name: string; last_name: string };

async function findStudent(
  request: any,
  query: string,
): Promise<Student> {
  const response = await request.get(
    `${API}/api/v1/clinic/students?query=${encodeURIComponent(query)}`,
    { headers: { "X-API-Key": API_KEY, Connection: "close" } },
  );
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  expect(body.students.length, `student ${query}`).toBeGreaterThan(0);
  return body.students[0];
}

async function post(request: any, pathName: string, data: Record<string, unknown>) {
  return request.post(`${API}${pathName}`, {
    headers: { "X-API-Key": API_KEY, Connection: "close" },
    data,
  });
}

test("clinic demo: refusal, consent, approval, attendance, evidence, patterns", async ({
  page,
  request,
}) => {
  mkdirSync(EVIDENCE, { recursive: true });
  const auth = { "X-API-Key": API_KEY, Connection: "close" };
  const studentC = await findStudent(request, "CLINIC-DEMO-003");
  const studentB = await findStudent(request, "CLINIC-DEMO-002");

  // 1. The SPA and the Clinic page.
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Clinic", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Clinic desk" })).toBeVisible();

  // 2. A student with no medication consent: visible refusal, no approval.
  await page.getByTestId("clinic-student-search").fill("CLINIC-DEMO-003");
  await page.getByRole("button", { name: "Search" }).click();
  await page.getByTestId("clinic-student-select").first().click();
  await page.getByTestId("clinic-open").click();
  await expect(page.getByTestId("clinic-episode")).toBeVisible({ timeout: 20_000 });
  const openedC = await request.get(
    `${API}/api/v1/clinic/episodes?student_id=${studentC.student_id}&limit=1`,
    { headers: auth },
  );
  expect(openedC.ok()).toBeTruthy();
  const episodeC = (await openedC.json()).episodes[0];
  await page.getByTestId("clinic-medication").selectOption("paracetamol");
  await page.getByTestId("clinic-medication-submit").click();
  await expect(page.getByTestId("clinic-refusal")).toContainText(
    /NO_CONSENT|CONSENT_EXPIRED/,
    { timeout: 20_000 },
  );
  await page.screenshot({
    path: path.join(EVIDENCE, "clinic-refusal.png"),
    fullPage: true,
  });
  const refusalCode = await page.getByTestId("clinic-refusal").textContent();
  const detailC = await request.get(
    `${API}/api/v1/clinic/episodes/${episodeC.episode_id}`,
    { headers: auth },
  );
  const detailCBody = await detailC.json();
  expect(detailCBody.episode.medications[0].status).toBe("REFUSED");
  expect(detailCBody.episode.medications[0].approval_id).toBeNull();

  // 3. A student with a valid seeded consent: stage medication, then approve
  //    through the real Approvals screen.
  await page.getByTestId("clinic-student-search").fill("CLINIC-DEMO-002");
  await page.getByRole("button", { name: "Search" }).click();
  await page.getByTestId("clinic-student-select").first().click();
  await page.getByLabel("Triage").selectOption("urgent");
  await page.getByTestId("clinic-open").click();
  await expect(page.getByTestId("clinic-episode")).toBeVisible({ timeout: 20_000 });
  await page.getByTestId("clinic-medication").selectOption("paracetamol");
  await page.getByTestId("clinic-medication-submit").click();
  const approvalLink = page.getByTestId("clinic-approval-link").first();
  await expect(approvalLink).toBeVisible({ timeout: 20_000 });
  const approvalHref = await approvalLink.getAttribute("href");
  const medicationApprovalId = String(approvalHref ?? "").split("#")[1] ?? "";
  expect(medicationApprovalId).toMatch(/^ACT-/);
  await approvalLink.click();
  await expect(page.getByRole("heading", { name: "Approval inbox" })).toBeVisible();
  const row = page.locator(`#${medicationApprovalId}`);
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.getByRole("button", { name: "Approve" }).first().click();
  await expect(page.getByText(/Write executed/)).toBeVisible({ timeout: 60_000 });

  // 4. Back to the same episode via the recent-episodes list.
  await page.getByRole("link", { name: "Clinic", exact: true }).click();
  await page.getByRole("button", { name: "Refresh" }).click();
  const episodeBResponse = await request.get(
    `${API}/api/v1/clinic/episodes?student_id=${studentB.student_id}&limit=10`,
    { headers: auth },
  );
  const episodeB = (await episodeBResponse.json()).episodes[0];
  const recentRow = page.getByRole("row", { name: new RegExp(String(episodeB.episode_id)) });
  await recentRow.getByRole("button", { name: "Open" }).click();
  await expect(page.getByTestId("clinic-episode")).toContainText(
    String(episodeB.episode_id),
  );

  // 5. Attendance through the approval gate, then verify the register.
  const attendance = await post(
    request,
    `/api/v1/clinic/episodes/${episodeB.episode_id}/attendance`,
    { effect: "medical_excused", minutes_present: 40 },
  );
  expect(attendance.ok()).toBeTruthy();
  const attendanceApproval = (await attendance.json()).approval_id;
  const attendanceExecuted = await post(
    request,
    `/api/v1/approvals/${attendanceApproval}/execute`,
    { decision: "approve", reviewer: "principal" },
  );
  expect(attendanceExecuted.ok()).toBeTruthy();

  // 6. Parent message (urgent episode bypasses the routine curfew), then close.
  const notification = await post(
    request,
    `/api/v1/clinic/episodes/${episodeB.episode_id}/notify`,
    { channel: "email", priority: "URGENT_COMPLIANCE" },
  );
  expect(notification.ok()).toBeTruthy();
  const notificationApproval = (await notification.json()).approval_id;
  const notificationExecuted = await post(
    request,
    `/api/v1/approvals/${notificationApproval}/execute`,
    { decision: "approve", reviewer: "principal" },
  );
  expect(notificationExecuted.ok()).toBeTruthy();
  const closed = await post(
    request,
    `/api/v1/clinic/episodes/${episodeB.episode_id}/close`,
    { outcome: "returned_to_class" },
  );
  expect(closed.ok()).toBeTruthy();
  const closedBody = await closed.json();
  expect(closedBody.episode.status).toBe("CLOSED");
  expect(closedBody.episode.episode_hash).toHaveLength(64);

  // 7. Evidence pack and patterns.
  await page.getByTestId("clinic-evidence-build").click();
  await expect(page.getByTestId("clinic-evidence")).toBeVisible({ timeout: 20_000 });
  const evidenceText = await page.getByTestId("clinic-evidence").textContent();
  expect(evidenceText).toContain("SHA-256");
  await page.getByTestId("clinic-patterns").scrollIntoViewIfNeeded();
  await expect(page.getByTestId("clinic-patterns")).toContainText(
    "Possible outbreak",
    { timeout: 20_000 },
  );
  await page.screenshot({
    path: path.join(EVIDENCE, "clinic.png"),
    fullPage: true,
  });

  const packResponse = await request.get(
    `${API}/api/v1/clinic/evidence-pack?student_id=${studentB.student_id}`,
    { headers: auth },
  );
  expect(packResponse.ok()).toBeTruthy();
  const pack = await packResponse.json();
  expect(pack.pack_hash).toHaveLength(64);
  const mar = await request.get(
    `${API}/api/v1/clinic/mar?student_id=${studentB.student_id}`,
    { headers: auth },
  );
  expect(mar.ok()).toBeTruthy();
  const marBody = await mar.json();
  expect(marBody.count).toBeGreaterThan(0);

  const patterns = await request.get(
    `${API}/api/v1/clinic/patterns?days=30`,
    { headers: auth },
  );
  expect(patterns.ok()).toBeTruthy();
  const patternBody = await patterns.json();
  expect(patternBody.patterns.length).toBeGreaterThan(0);

  writeFileSync(
    path.join(EVIDENCE, "clinic-result.json"),
    JSON.stringify(
      {
        verified_at: new Date().toISOString(),
        student_no_consent: studentC.student_id,
        refusal_code: refusalCode,
        student_with_consent: studentB.student_id,
        medication_approval_id: medicationApprovalId,
        attendance_approval_id: attendanceApproval,
        notification_approval_id: notificationApproval,
        episode_id: episodeB.episode_id,
        episode_status: closedBody.episode.status,
        episode_hash: closedBody.episode.episode_hash,
        pack_hash: pack.pack_hash,
        pack_counts: pack.counts,
        mar_count: marBody.count,
        pattern_counts: patternBody.counts,
        offline: "MSOE_LLM_EXTERNAL=off",
      },
      null,
      2,
    ) + "\n",
  );
});
