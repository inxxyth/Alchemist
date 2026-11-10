import { expect, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EVIDENCE =
  process.env.MSOE_EVIDENCE_DIR ?? path.resolve(HERE, "../../evidence/g6");

const HERO_GOAL =
  "Why did Grade 7 attendance drop this term, and what should we do?";
const UNGROUNDED_GOAL = "What is our carbon footprint?";

test("agent demo: trace, refusal, approval jump, approved side effect", async ({
  page,
  request,
}) => {
  mkdirSync(EVIDENCE, { recursive: true });
  const auth = { "X-API-Key": API_KEY, Connection: "close" };

  // 1. The SPA served by the API, signed in with the demo service key.
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Agent", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Agent run" })).toBeVisible();

  // 2. Hero goal: the plan + tool trace renders and the measured request is
  //    inside the stage budget. The number is read from the UI, not assumed.
  await page.getByTestId("agent-goal").fill(HERO_GOAL);
  const priorRunId =
    (await page.getByTestId("agent-summary").getAttribute("data-run-id")) ?? "";
  await page.getByTestId("agent-run").click();
  // The page may have auto-loaded a recent run; wait for *this* run's summary
  // and a measured elapsed value before reading it.
  await expect(page.getByTestId("agent-summary")).not.toHaveAttribute(
    "data-run-id",
    priorRunId,
    { timeout: 20_000 },
  );
  await expect(page.getByTestId("agent-summary")).toHaveAttribute(
    "data-run-status",
    "AWAITING_HUMAN",
  );
  await expect(page.getByTestId("agent-elapsed")).not.toHaveAttribute(
    "data-elapsed-ms",
    "",
  );
  const elapsedRaw = await page.getByTestId("agent-elapsed").getAttribute(
    "data-elapsed-ms",
  );
  const elapsedMs = Number(elapsedRaw);
  expect(Number.isFinite(elapsedMs)).toBe(true);
  expect(elapsedMs, `measured ${elapsedRaw} ms`).toBeLessThan(300);
  await expect(page.getByText("100% offline (MSOE_LLM_EXTERNAL=off)")).toBeVisible();
  await expect(page.getByTestId("agent-timeline")).toContainText("attendance.classify");
  await expect(page.getByTestId("agent-timeline")).toContainText("policy.lookup");
  await expect(page.getByTestId("agent-timeline")).toContainText("graph.evidence_path");
  await expect(page.getByTestId("agent-guardrails")).toContainText("AWAITING_HUMAN");
  let heroRunId = "";

  // 3. Ungrounded goal: a visible REFUSED banner with the refusal code. The
  //    hero's staged approval stays on screen in the invariant gate.
  await page.getByTestId("agent-ungrounded").click();
  const refusal = page.getByTestId("agent-refusal");
  await expect(refusal).toBeVisible({ timeout: 20_000 });
  await expect(refusal).toContainText("REFUSED / NO_EVIDENCE");
  await expect(refusal).toContainText(UNGROUNDED_GOAL);

  // 3b. The screenshot is the one-slide moment: the hero trace + evidence
  //     path stay on screen while the refusal banner records the second goal.
  await page.getByRole("button", { name: "Attendance hero goal" }).click();
  await expect(page.getByTestId("agent-summary")).toHaveAttribute(
    "data-run-status",
    "AWAITING_HUMAN",
    { timeout: 20_000 },
  );
  await expect(refusal).toBeVisible();
  await expect(page.getByTestId("agent-timeline")).toContainText(
    "attendance.classify",
  );
  const shownElapsedRaw = await page.getByTestId("agent-elapsed").getAttribute(
    "data-elapsed-ms",
  );
  const shownElapsedMs = Number(shownElapsedRaw);
  expect(Number.isFinite(shownElapsedMs)).toBe(true);
  expect(shownElapsedMs, `shown ${shownElapsedRaw} ms`).toBeLessThan(300);
  const gateLink = page.getByTestId("agent-gate-approval");
  await expect(gateLink).toBeVisible();
  heroRunId = String(
    await page.getByTestId("agent-summary").getAttribute("data-run-id"),
  );
  const approvalHref = await gateLink.getAttribute("href");
  const approvalId = String(approvalHref ?? "").split("#")[1] ?? "";
  expect(approvalId).toMatch(/^ACT-/);
  await page.screenshot({
    path: path.join(EVIDENCE, "agent.png"),
    fullPage: true,
  });

  // 4. Approval jump: the existing approvals UI scrolls to and expands the
  //    staged action, then a human approves it.
  await gateLink.click();
  await expect(page).toHaveURL(new RegExp(`#${approvalId}$`));
  await expect(page.getByRole("heading", { name: "Approval inbox" })).toBeVisible();
  const row = page.locator(`#${approvalId}`);
  await expect(row).toBeVisible({ timeout: 30_000 });
  await expect(row).toContainText(approvalId);

  // The UAE 20:00-07:00 GST curfew is enforced server-side (M4). The stage
  // runbook schedules demos outside it, but the gate itself must be proven
  // whenever this suite runs: either the human release executes the write, or
  // the hold is the documented one and nothing was written. Never both.
  const stagedDetail = await request.get(
    `${API}/api/v1/approvals/${approvalId}`,
    { headers: auth },
  );
  expect(stagedDetail.ok()).toBeTruthy();
  const readiness = (await stagedDetail.json()).readiness ?? {};
  const curfewBlocked = (readiness.blockers ?? []).some(
    (blocker: Record<string, any>) =>
      blocker.code === "CURFEW_ACTIVE" &&
      String(blocker.detail).includes("UAE_SCHOOL_CURFEW_2000_0700_GST"),
  );

  await row.getByRole("button", { name: "Approve" }).first().click();
  if (curfewBlocked) {
    await expect(page.locator(".inline-message")).toContainText(
      "held until 07:00 GST",
      { timeout: 30_000 },
    );
  } else {
    await expect(page.getByText(/Write executed/)).toBeVisible({ timeout: 60_000 });
  }
  await page.screenshot({
    path: path.join(EVIDENCE, "agent-approval.png"),
    fullPage: true,
  });

  // 5. Both audit facts exist for this action: the human decision and the
  //    side effect it authorised (EVENT_SIDE_EFFECT / EXECUTED).
  const auditResponse = await request.get(`${API}/api/v1/audit/log?limit=200`, {
    headers: auth,
  });
  expect(auditResponse.ok()).toBeTruthy();
  const audit = await auditResponse.json();
  const relevant = audit.entries.filter(
    (entry: Record<string, any>) =>
      String(entry.detail?.action_id) === approvalId,
  );
  const approval = relevant.find(
    (entry: Record<string, any>) =>
      entry.event_type === "approval_decision" && entry.outcome === "APPROVED",
  );
  const sideEffect = relevant.find(
    (entry: Record<string, any>) =>
      entry.event_type === "side_effect" && entry.outcome === "EXECUTED",
  );
  const held = relevant.find(
    (entry: Record<string, any>) =>
      entry.event_type === "approval_decision" && entry.outcome === "BLOCKED",
  );
  if (curfewBlocked) {
    expect(held, "approval_decision/BLOCKED by the curfew").toBeTruthy();
    expect(sideEffect, "no side effect while the curfew holds").toBeFalsy();
    expect(approval, "no APPROVED decision while the curfew holds").toBeFalsy();
    const stillPending = await request.get(
      `${API}/api/v1/approvals/${approvalId}`,
      { headers: auth },
    );
    expect((await stillPending.json()).status).toBe("PENDING_HUMAN_APPROVAL");
  } else {
    expect(approval, "approval_decision/APPROVED").toBeTruthy();
    expect(sideEffect, "side_effect/EXECUTED").toBeTruthy();
  }

  // 6. The staged run is re-readable and still shows zero unapproved writes.
  const detail = await request.get(`${API}/api/v1/agent/runs/${heroRunId}`, {
    headers: auth,
  });
  expect(detail.ok()).toBeTruthy();
  const run = await detail.json();
  expect(run.status).toBe("AWAITING_HUMAN");
  const propose = (run.steps ?? []).find(
    (step: Record<string, any>) => step.phase === "PROPOSE",
  );
  expect(propose?.approval_id).toBe(approvalId);
  expect(propose?.outbox_id).toBeNull();

  writeFileSync(
    path.join(EVIDENCE, "agent-result.json"),
    JSON.stringify(
      {
        verified_at: new Date().toISOString(),
        hero_run_id: heroRunId,
        hero_status: run.status,
        measured_elapsed_ms: shownElapsedMs,
        first_hero_elapsed_ms: elapsedMs,
        offline: "MSOE_LLM_EXTERNAL=off",
        refusal: {
          goal: UNGROUNDED_GOAL,
          status: "REFUSED",
          code: "NO_EVIDENCE",
        },
        approval_id: approvalId,
        curfew_blocked: curfewBlocked,
        audit: {
          approval_entry_id: approval?.id,
          blocked_entry_id: held?.id,
          side_effect_entry_id: sideEffect?.id,
        },
      },
      null,
      2,
    ) + "\n",
  );
});
