/**
 * Record the 20-second human-gate insert for the 2:00 demo.
 *
 * The hero take is kept; this only re-shoots the approval panel after the
 * seeded basis was made structured, so the panel shows real evidence instead
 * of "No structured basis was recorded". Same UI, same three pending actions,
 * same rule: nothing is approved or executed.
 *
 * Usage (from web/): node scripts/record-approvals.cjs
 * Output: /tmp/opencode/demo-raw/take-1/approvals-raw.webm
 */

const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const API = process.env.MSOE_API_URL || "http://127.0.0.1:8000";
const KEY = process.env.MSOE_API_KEY || "demo-api-key-2026";
const OUT = process.env.DEMO_OUT_DIR || "/tmp/opencode/demo-raw/take-1";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function main() {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch({ headless: true });

  const auth = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  const authPage = await auth.newPage();
  await authPage.goto(`${API}/app/`);
  await authPage.waitForSelector("#service-key", { timeout: 60_000 });
  await authPage.locator("#service-key").fill(KEY);
  await authPage.getByRole("button", { name: "Sign in" }).click();
  await authPage.waitForFunction(() => document.body.innerText.includes("Sign out"), {
    timeout: 60_000,
  });
  const storageState = path.join(OUT, "auth.json");
  await auth.storageState({ path: storageState });
  await auth.close();

  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    storageState,
    recordVideo: { dir: OUT, size: { width: 1920, height: 1080 } },
  });
  const page = await context.newPage();
  const video = page.video();

  await page.goto(`${API}/app/approvals`);
  await page.waitForSelector("text=Approval inbox", { timeout: 60_000 });
  await page.waitForSelector("text=Showing 3 of 3", { timeout: 60_000 });
  await sleep(2_500);

  const row = page.getByRole("button", { name: "ACT-DEMO-GRADE" });
  await row.first().click();
  // Wait for the detail panel, not just the spinner.
  await page.waitForSelector("text=Ready to execute", { timeout: 60_000 });
  await sleep(2_000);
  await page.mouse.wheel(0, 260);
  await sleep(3_000);
  await page.mouse.wheel(0, -120);
  await sleep(3_000);

  await page.screenshot({ path: path.join(OUT, "shot-approvals-insert.png") });
  await context.close();
  await browser.close();

  const videoPath = await video.path().catch(() => null);
  const target = path.join(OUT, "approvals-raw.webm");
  if (videoPath) fs.copyFileSync(videoPath, target);
  console.log(`video: ${videoPath ? target : "missing"}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
