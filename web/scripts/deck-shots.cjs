/**
 * Capture clean stills of the real Alan UI for the pitch deck.
 *
 * Sign-in happens in a separate context so the service key never lands in a
 * frame. Every shot is the live app on the synthetic demo tenant.
 *
 * Usage (from web/): node scripts/deck-shots.cjs
 * Output: ~/Desktop/alan-demo-raw/deck-shots/*.png (1920x1080 @2x)
 */

const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const os = require("os");

const API = process.env.MSOE_API_URL || "http://127.0.0.1:8000";
const KEY = process.env.MSOE_API_KEY || "demo-api-key-2026";
const OUT =
  process.env.DECK_SHOT_DIR ||
  path.join(os.homedir(), "Desktop/alan-demo-raw/deck-shots");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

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
  const statePath = path.join(OUT, "auth-state.json");
  await auth.storageState({ path: statePath });
  await auth.close();

  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 2,
    storageState: statePath,
  });
  const page = await context.newPage();

  const shot = async (name) => {
    await page.screenshot({ path: path.join(OUT, `${name}.png`) });
    console.log("shot", name);
  };

  try {
    // 1. Home
    await page.goto(`${API}/app/plugin`);
    await page.waitForSelector(".alan-agent-greeting h1", { timeout: 60_000 });
    await sleep(1500);
    await shot("01-home");

    // 2. Open a recent thread so the goal rail renders, then the hero goal.
    const recent = page
      .locator("button")
      .filter({ hasText: /Send the parent email|What is our carbon footprint/ })
      .first();
    await recent.click();
    await page.waitForSelector(".alan-goal-rail", { timeout: 30_000 });

    const hero = page
      .locator(".alan-goal-rail button")
      .filter({ hasText: /Investigate Grade 9 across/ })
      .first();
    await hero.click();

    await page.waitForSelector('[data-testid="agent-outcome"]', { timeout: 60_000 });
    await shot("02-outcome");

    // 3. Evidence table further down the brief
    await page.mouse.wheel(0, 520);
    await sleep(900);
    await shot("03-evidence");

    // 4. Artifact panel
    if ((await page.locator('[data-testid="artifact-panel"]').count()) > 0) {
      await page.waitForSelector('[data-testid="artifact-panel"]', { timeout: 60_000 });
      await sleep(1200);
      await shot("04-artifact");
    }

    // 5. Approval queue
    await page.goto(`${API}/app/approvals`);
    await page.waitForSelector("table, .approval-row, [data-testid='approvals']", {
      timeout: 60_000,
    });
    await sleep(1500);
    await shot("05-approvals");

    // 6. One approval open: basis, evidence, preflight
    const row = page
      .locator("a, button, tr")
      .filter({ hasText: /ACT-DEMO-GRADE|Grading/ })
      .first();
    if ((await row.count()) > 0) {
      await row.click();
      await sleep(1800);
      await shot("06-approval-detail");
    }
  } finally {
    await context.close();
    await browser.close();
  }

  fs.rmSync(statePath, { force: true });
  console.log("done ->", OUT);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
