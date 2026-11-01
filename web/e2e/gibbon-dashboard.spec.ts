import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const GIBBON = process.env.MSOE_GIBBON_URL ?? "http://127.0.0.1:8080";
const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";
const MAILHOG = process.env.MSOE_MAILHOG_URL ?? "http://127.0.0.1:8025";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EVIDENCE = process.env.MSOE_EVIDENCE_DIR
  ?? path.resolve(HERE, "../../evidence/g6");

const AUTH = { "X-API-Key": API_KEY, Connection: "close" };

function mysql(query: string): string {
  // The demo root password lives only in the container environment, never in
  // this process list or in the evidence output.
  return execFileSync(
    "podman",
    ["exec", "gibbon_db", "sh", "-c",
      `mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -B gibbon -e "${query}"`],
    { encoding: "utf8" },
  ).trim();
}

test("Gibbon login to dashboard, compliance, approval, Gibbon write, email, and audit", async ({
  page,
  request,
}) => {
  mkdirSync(EVIDENCE, { recursive: true });

  // 1. Gibbon login — the only credential the reviewer types.
  await page.goto(`${GIBBON}/index.php`);
  await page.locator("#username").fill("msoe_admin");
  await page.locator("#password").fill("msoe_admin_2026");
  await page.locator("#Login").click();
  await expect(page.locator("body")).toContainText("MSOE Dashboard");

  // 2. The module renders the real SPA (not an iframe-count placeholder).
  const modulePath = encodeURIComponent("/modules/MSOE Dashboard/msoeDashboard.php");
  await page.goto(`${GIBBON}/index.php?q=${modulePath}`);
  const frame = page.frameLocator("iframe.msoe-dashboard-frame");
  await expect(frame.getByRole("heading", { name: "Operations dashboard" }))
    .toBeVisible({ timeout: 45_000 });
  await expect(frame.getByText("SIS sync")).toBeVisible();
  await page.screenshot({ path: path.join(EVIDENCE, "dashboard.png"), fullPage: true });

  // 3. Compliance scan through the UI.
  await frame.getByRole("link", { name: "Compliance", exact: true }).click();
  await expect(frame.getByRole("heading", { name: "Compliance and safeguarding" }))
    .toBeVisible();
  await frame.getByRole("button", { name: "Run compliance scan" }).click();
  await expect(frame.getByText("Students scanned")).toBeVisible({ timeout: 60_000 });
  await page.screenshot({ path: path.join(EVIDENCE, "compliance.png"), fullPage: true });

  // 4. Approve a parent notification in the inbox.  The demo database holds
  // both Gibbon-synced students and seed-only demo students; only the former
  // have a resolvable Gibbon parent, so choose a writable action by email.
  const gibbonEmails = new Set(
    mysql("SELECT email FROM gibbonPerson WHERE email IS NOT NULL AND email <> ''")
      .split("\n"),
  );
  const pendingResponse = await request.get(
    `${API}/api/v1/approvals/pending`,
    { headers: AUTH },
  );
  expect(pendingResponse.ok()).toBeTruthy();
  const pending = await pendingResponse.json();
  const candidate = pending.pending_actions.find(
    (action: Record<string, any>) =>
      action.action === "SEND_PARENT_NOTIFICATION"
      && gibbonEmails.has(String(action.payload?.to ?? "")),
  );
  expect(candidate, "a notification with a Gibbon parent").toBeTruthy();

  await frame.getByRole("link", { name: "Approvals", exact: true }).click();
  await expect(frame.getByRole("heading", { name: "Approval inbox" })).toBeVisible();
  const notificationRow = frame
    .locator("tr")
    .filter({ hasText: candidate.action_id })
    .first();
  await expect(notificationRow).toBeVisible({ timeout: 45_000 });
  await notificationRow.getByRole("button", { name: "Approve" }).click();
  const status = frame.locator("[role=status]").first();
  await expect(status).toContainText("Write executed", { timeout: 60_000 });
  const statusText = (await status.textContent()) ?? "";
  const actionID = statusText.match(/ACT-\d+/)?.[0];
  expect(actionID).toBe(candidate.action_id);
  await page.screenshot({ path: path.join(EVIDENCE, "approvals.png"), fullPage: true });

  // 5. The stored outbox result proves the real adapter write happened.
  let outboxRow: Record<string, any> | null = null;
  await expect
    .poll(async () => {
      const response = await request.get(
        `${API}/api/v1/outbox?status=SUCCEEDED&limit=200`,
        { headers: AUTH },
      );
      expect(response.ok()).toBeTruthy();
      const body = await response.json();
      outboxRow = body.outbox.find(
        (row: Record<string, any>) => row.action_id === actionID,
      ) ?? null;
      return outboxRow !== null;
    }, { timeout: 30_000 })
    .toBe(true);
  expect(outboxRow!.target).toBe("gibbonMessenger");
  const result = outboxRow!.result;
  expect(result.table).toBe("gibbonMessenger");
  const messengerID = Number(result.messenger_id);
  expect(messengerID).toBeGreaterThan(0);
  expect(result.recipient_emails.length).toBeGreaterThan(0);
  expect(result.mailhog.message_id).toBeTruthy();

  // 6. The Gibbon row really exists, with target + receipt rows.
  const counts = mysql(
    "SELECT (SELECT COUNT(*) FROM gibbonMessenger "
      + `WHERE gibbonMessengerID=${messengerID} AND status='Draft' AND email='Y' `
      + `AND emailReport LIKE '%[msoe:${actionID}]%'), `
      + `(SELECT COUNT(*) FROM gibbonMessengerTarget WHERE gibbonMessengerID=${messengerID}), `
      + `(SELECT COUNT(*) FROM gibbonMessengerReceipt WHERE gibbonMessengerID=${messengerID})`,
  ).split(/\s+/).map(Number);
  expect(counts[0]).toBe(1);
  expect(counts[1]).toBeGreaterThan(0);
  expect(counts[2]).toBeGreaterThan(0);

  // 7. The email was delivered to MailHog.
  const mailResponse = await request.get(`${MAILHOG}/api/v2/messages`);
  expect(mailResponse.ok()).toBeTruthy();
  const mail = await mailResponse.json();
  const messageID = String(result.mailhog.message_id);
  const delivered = mail.items.find((item: Record<string, any>) => {
    const headers = item.Content?.Headers?.["Message-ID"] ?? [];
    return headers.some((value: string) => value.includes(messageID));
  });
  expect(delivered, `MailHog has ${messageID}`).toBeTruthy();

  // 8. Both audit facts are present: approval decision + executed side effect.
  const auditResponse = await request.get(
    `${API}/api/v1/audit/log?limit=200`,
    { headers: AUTH },
  );
  expect(auditResponse.ok()).toBeTruthy();
  const audit = await auditResponse.json();
  const relevant = audit.entries.filter(
    (entry: Record<string, any>) => String(entry.detail?.action_id) === actionID,
  );
  const approval = relevant.find(
    (entry: Record<string, any>) =>
      entry.event_type === "approval_decision" && entry.outcome === "APPROVED",
  );
  const sideEffect = relevant.find(
    (entry: Record<string, any>) =>
      entry.event_type === "side_effect" && entry.outcome === "EXECUTED",
  );
  expect(approval, "approval_decision/APPROVED").toBeTruthy();
  expect(sideEffect, "side_effect/EXECUTED").toBeTruthy();

  await frame.getByRole("link", { name: "Audit", exact: true }).click();
  await expect(frame.getByRole("heading", { name: "Audit log" })).toBeVisible();
  await page.screenshot({ path: path.join(EVIDENCE, "audit.png"), fullPage: true });

  writeFileSync(
    path.join(EVIDENCE, "e2e-result.json"),
    JSON.stringify({
      verified_at: new Date().toISOString(),
      action_id: actionID,
      outbox_id: outboxRow!.id,
      messenger_id: messengerID,
      mailhog_message_id: messageID,
      recipient_emails: result.recipient_emails,
      gibbon_rows: { messenger: counts[0], target: counts[1], receipt: counts[2] },
      audit: {
        approval_entry_id: approval?.id,
        side_effect_entry_id: sideEffect?.id,
      },
    }, null, 2) + "\n",
  );
});
