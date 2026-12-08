/**
 * Record the document-panel insert for the 2:00 demo.
 *
 * The home only lists goals that need attention, so the completed hero goal is
 * reached through the goal rail: open any recent thread, then click the Grade 9
 * goal in the rail. The finished document auto-opens. Same artifact, same run,
 * same UI.
 *
 * Usage (from web/): node scripts/record-artifact.cjs
 * Output: /tmp/opencode/demo-raw/take-1/artifact-raw.webm + artifact-marks.json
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
  const storageState = path.join(OUT, "auth-artifact.json");
  await auth.storageState({ path: storageState });
  await auth.close();

  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    storageState,
    recordVideo: { dir: OUT, size: { width: 1920, height: 1080 } },
  });
  const page = await context.newPage();
  const startedAt = Date.now();
  const marks = [];
  const mark = (name) => {
    const at = Date.now();
    marks.push({ name, offsetMs: at - startedAt });
    console.log(`[mark +${((at - startedAt) / 1000).toFixed(1)}s] ${name}`);
  };
  const video = page.video();

  try {
    await page.goto(`${API}/app/plugin`);
    await page.waitForSelector(".alan-agent-greeting h1", { timeout: 60_000 });
    await sleep(1_200);
    mark("home");

    // Open any recent thread so the goal rail renders.
    const recent = page
      .locator(".alan-agent-recent button, .alan-recent-goal, button")
      .filter({ hasText: /Send the parent email|What is our carbon footprint/ })
      .first();
    if ((await recent.count()) > 0) {
      await recent.click();
    } else {
      await page.getByRole("button", { name: /Send the parent email/ }).first().click();
    }
    await page.waitForSelector(".alan-goal-rail", { timeout: 30_000 });
    mark("rail");

    const hero = page
      .locator(".alan-goal-rail button")
      .filter({ hasText: /Investigate Grade 9 across/ })
      .first();
    await hero.click();
    mark("hero_click");

    await page.waitForSelector('[data-testid="agent-outcome"]', { timeout: 60_000 });
    await page.waitForSelector('[data-testid="artifact-panel"]', { timeout: 90_000 });
    mark("panel");
    await sleep(2_000);

    const body = page.getByTestId("artifact-panel-body");
    for (let step = 0; step < 2; step += 1) {
      await body.evaluate((el) => el.scrollBy(0, 300)).catch(() => {});
      await sleep(2_200);
    }
    await sleep(1_500);
    await body.evaluate((el) => el.scrollBy(0, -240)).catch(() => {});
    await sleep(2_000);
    mark("end");

    await page.screenshot({ path: path.join(OUT, "shot-artifact-insert.png") });
  } finally {
    await context.close();
    await browser.close();
  }

  const videoPath = await video.path().catch(() => null);
  const target = path.join(OUT, "artifact-raw.webm");
  if (videoPath) fs.copyFileSync(videoPath, target);
  fs.writeFileSync(
    path.join(OUT, "artifact-marks.json"),
    JSON.stringify({ startedAt, marks }, null, 2),
  );
  console.log(`video: ${videoPath ? target : "missing"}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
