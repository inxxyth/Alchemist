import { expect, test, type APIRequestContext } from "@playwright/test";

// M1 gate: reject with a note -> the note is persisted -> a scrubbed memory
// chip exists -> a human can re-stage in one click -> exactly one new pending
// row and zero outbox rows.
//
// The run is staged through the existing audited agent loop, so the action is a
// real one. The note carries a per-run marker, which is what the assertions key
// on — the demo database may hold other rejections.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const AUTH = { "X-API-Key": API_KEY, Connection: "close" };

const HERO_GOAL =
  "Draft an absence notice for the chronic absence case in Grade 7";

interface StagedRun {
  outcome?: { approval_id?: string | null };
}

async function stageAnAction(request: APIRequestContext): Promise<string> {
  const run = await request.post(`${API}/api/v1/agent/run`, {
    headers: AUTH,
    data: { goal: HERO_GOAL },
  });
  expect(run.ok(), await run.text()).toBeTruthy();
  const body = (await run.json()) as StagedRun;
  const approvalId = body.outcome?.approval_id ?? "";
  // A goal that stages nothing cannot prove the rejection path.
  expect(approvalId, "the hero goal must stage an approval").toMatch(/^ACT-/);
  return approvalId;
}

async function pendingIds(request: APIRequestContext): Promise<string[]> {
  const response = await request.get(`${API}/api/v1/approvals/pending`, {
    headers: AUTH,
  });
  const body = (await response.json()) as {
    pending_actions: { action_id: string }[];
  };
  return body.pending_actions.map((row) => row.action_id);
}

async function outboxFor(
  request: APIRequestContext,
  actionId: string,
): Promise<unknown[]> {
  const response = await request.get(`${API}/api/v1/outbox?limit=500`, {
    headers: AUTH,
  });
  const body = (await response.json()) as {
    outbox?: { action_id: string }[];
  };
  return (body.outbox ?? []).filter((row) => row.action_id === actionId);
}

test("a rejection keeps its note, its chip, and can be re-staged once", async ({
  page,
  request,
}) => {
  const marker = `e2e-${Date.now()}`;
  const note = `Synthetic rejection ${marker}: wrong cohort, retry after the roster fix.`;
  const actionId = await stageAnAction(request);

  // 1. The human rejects with a reason through the existing endpoint.
  const rejected = await request.post(
    `${API}/api/v1/approvals/${actionId}/execute`,
    {
      headers: AUTH,
      data: { decision: "reject", reviewer: "principal", note },
    },
  );
  expect(rejected.ok(), await rejected.text()).toBeTruthy();
  expect((await rejected.json()).status).toBe("REJECTED");

  // A rejection must never reach the outbox.
  expect(await outboxFor(request, actionId)).toEqual([]);

  // 2. The inbox shows the note and the memory chip that carries it.
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("link", { name: "Approvals", exact: true }).first().click();
  await expect(page.getByRole("heading", { name: "Approval inbox" })).toBeVisible();

  const panel = page
    .locator(".rejection-item")
    .filter({ hasText: marker });
  await expect(panel).toBeVisible();
  await expect(panel.getByTestId("rejection-note")).toContainText("wrong cohort");

  const chip = panel.getByTestId("rejection-memory");
  await expect(chip).toBeVisible();
  await expect(chip).toContainText("workflow");
  await expect(chip).toContainText("rejection:");
  await expect(chip).toContainText("explicit");

  // 3. One click re-stages it, and says so without claiming a write.
  const before = await pendingIds(request);
  await panel.getByTestId("approval-restage").click();
  // The status line is scoped to this panel: other rejections already carry
  // their own "Already re-staged as" labels.
  const status = page.locator(".rejection-list .inline-message");
  await expect(status).toContainText("re-staged as ACT-");
  await expect(status).toContainText("nothing was executed");

  const after = await pendingIds(request);
  const added = after.filter((id) => !before.includes(id));
  expect(added, "exactly one new pending row").toHaveLength(1);
  expect(await outboxFor(request, added[0])).toEqual([]);
  expect(await outboxFor(request, actionId)).toEqual([]);

  // 4. A second click cannot double the queue.
  await page.getByRole("button", { name: "Refresh" }).click();
  const rerunPanel = page
    .locator(".rejection-item")
    .filter({ hasText: marker });
  await expect(rerunPanel).toContainText(/Already re-staged as ACT-/);
  await expect(rerunPanel.getByTestId("approval-restage")).toHaveCount(0);

  const finalPending = await pendingIds(request);
  expect(finalPending.filter((id) => !before.includes(id))).toHaveLength(1);

  // 5. The detail response explains the rejection, read-only.
  const detail = await request.get(
    `${API}/api/v1/approvals/${actionId}`,
    { headers: AUTH },
  );
  const record = (await detail.json()) as {
    status: string;
    rejection: { note: string; memory: { scope: string } | null };
  };
  expect(record.status).toBe("REJECTED");
  expect(record.rejection.note).toContain("wrong cohort");
  expect(record.rejection.memory?.scope).toBe("workflow");
});

test("the reconciler reports no mismatch for a clean reject and re-stage", async ({
  request,
}) => {
  const actionId = await stageAnAction(request);
  await request.post(`${API}/api/v1/approvals/${actionId}/execute`, {
    headers: AUTH,
    data: { decision: "reject", reviewer: "principal", note: "synthetic" },
  });
  await request.post(`${API}/api/v1/approvals/${actionId}/restage`, {
    headers: AUTH,
    data: {},
  });

  const report = await request.get(
    `${API}/api/v1/approvals/reconciliation`,
    { headers: AUTH },
  );
  expect(report.ok(), await report.text()).toBeTruthy();
  const body = (await report.json()) as {
    read_only: boolean;
    repaired: boolean;
    findings: { kind: string; action_id: string }[];
  };
  expect(body.read_only).toBe(true);
  expect(body.repaired).toBe(false);
  // This run's two actions must not appear in any finding.
  expect(
    body.findings.filter((finding) => finding.action_id === actionId),
  ).toEqual([]);
});
