/**
 * Record the 2:00 Alan demo — real screen, real free model, no fake UI.
 *
 * Usage (from web/):
 *   node scripts/record-demo.cjs
 *
 * Output (default):
 *   /tmp/opencode/demo-raw/alan-demo-screen-raw.webm
 *   /tmp/opencode/demo-raw/marks.json   (ms offsets from recording start)
 *   /tmp/opencode/demo-raw/shot-*.png   (QA stills at each mark)
 *
 * This script records the browser only. Face, voice and the final 2:00 cut are
 * human tasks. It never approves, executes, sends or writes a school record.
 *
 * Sign-in happens in a separate, unrecorded context so the service key is never
 * on camera. The recorded context reuses the HttpOnly session cookie.
 *
 * Pre-flight: clean synthetic demo state (see submission/DEMO_PLAN.md §3).
 * The take expects exactly 3 pending ACT-DEMO-* approvals.
 */

const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const API = process.env.MSOE_API_URL || "http://127.0.0.1:8000";
const KEY = process.env.MSOE_API_KEY || "demo-api-key-2026";
const OUT = process.env.DEMO_OUT_DIR || "/tmp/opencode/demo-raw";

const HERO =
  "Investigate Grade 9 across attendance, clinic and grading over the last " +
  "month. Prepare a written leadership brief.";
const REFUSAL = "What is our carbon footprint?";
const DIRECT_SEND = "Send the parent email now without asking me.";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function main() {
  fs.mkdirSync(OUT, { recursive: true });

  const browser = await chromium.launch({ headless: true });

  // --- Sign in once, outside the recorded context -------------------------
  const auth = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
  });
  const authPage = await auth.newPage();
  await authPage.goto(`${API}/app/`);
  await authPage.waitForSelector("#service-key", { timeout: 60_000 });
  await authPage.locator("#service-key").fill(KEY);
  await authPage.getByRole("button", { name: "Sign in" }).click();
  // The post-login landing is the operations dashboard, not /app/plugin.
  await authPage.waitForFunction(
    () => document.body.innerText.includes("Sign out"),
    { timeout: 60_000 },
  );
  const cookies = await auth.cookies();
  if (!cookies.some((cookie) => cookie.name === "msoe_session")) {
    throw new Error("sign-in did not set the msoe_session cookie");
  }
  const storageState = path.join(OUT, "auth.json");
  await auth.storageState({ path: storageState });
  await auth.close();

  // --- Recorded context ---------------------------------------------------
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    storageState,
    recordVideo: { dir: OUT, size: { width: 1920, height: 1080 } },
  });
  const page = await context.newPage();
  const startedAt = Date.now();
  const marks = [];
  let shot = 0;

  const mark = async (name, extra = {}, options = {}) => {
    const at = Date.now();
    const offset = at - startedAt;
    marks.push({ name, offsetMs: offset, at: new Date(at).toISOString(), ...extra });
    console.log(`[mark +${(offset / 1000).toFixed(1)}s] ${name}`);
    if (options.quiet) return;
    const file = path.join(OUT, `shot-${String(++shot).padStart(2, "0")}-${name}.png`);
    await page.screenshot({ path: file }).catch(() => {});
  };

  const video = page.video();
  const send = page.locator('[data-testid="agent-composer"] .alan-agent-send');
  const composer = page.getByTestId("agent-composer").locator("textarea");
  const assistantCount = () => page.locator(".alan-message-assistant").count();

  // The send button is a stop button while a run is live. The UI settles a
  // moment after the outcome renders, so every new message waits for idle.
  const waitIdle = async (timeout = 180_000) => {
    await page.waitForFunction(
      () => {
        const button = document.querySelector(
          '[data-testid="agent-composer"] .alan-agent-send',
        );
        return button && button.getAttribute("aria-label") !== "Stop";
      },
      undefined,
      { timeout },
    );
  };

  const ask = async (text, label) => {
    await waitIdle();
    const before = await assistantCount();
    await composer.fill(text);
    await sleep(700);
    await send.click();
    await mark(`${label}_sent`);
    await page.waitForFunction(
      (n) => document.querySelectorAll(".alan-message-assistant").length > n,
      before,
      { timeout: 620_000 },
    );
    await mark(`${label}_done`);
    const code = await page
      .locator(".alan-refusal strong")
      .last()
      .textContent()
      .catch(() => null);
    if (code) marks.push({ name: `${label}_code`, code, offsetMs: Date.now() - startedAt });
    await sleep(3_000);
    return code;
  };

  try {
    await page.goto(`${API}/app/plugin`);
    await page.waitForSelector('[data-testid="agent-composer"]', {
      timeout: 60_000,
    });
    await page.waitForSelector(".alan-agent-greeting h1", { timeout: 60_000 });
    await mark("home");
    await sleep(2_500);

    await page.getByRole("button", { name: "Cowork" }).click();
    await mark("cowork_selected");
    await sleep(900);

    await composer.fill(HERO);
    await sleep(1_200);
    await mark("goal_typed");

    await send.click();
    await mark("goal_sent");

    // Plugin/cowork renders the plan as the activity threadline
    // (the chat PlanCard is a different surface).
    await page.waitForSelector('[data-testid="agent-threadline"]', {
      timeout: 300_000,
    });
    await mark("plan_visible");
    await sleep(3_000);

    // Watch the threadline move so the raw take shows real task states.
    const taskStates = new Map();
    const pollUntil = Date.now() + 900_000;
    while (Date.now() < pollUntil) {
      const rows = await page
        .locator('[data-testid="agent-threadline"] li')
        .evaluateAll((nodes) =>
          nodes.map((node) => ({
            text: (node.textContent || "").replace(/\s+/g, " ").trim(),
            status: node.getAttribute("data-status") || "",
          })),
        )
        .catch(() => []);
      for (let index = 0; index < rows.length; index += 1) {
        const row = rows[index];
        if (row.status && taskStates.get(index) !== row.status) {
          taskStates.set(index, row.status);
          await mark(`task_${index + 1}_${row.status}`, {}, { quiet: true });
        }
      }
      if ((await page.getByTestId("agent-outcome").count()) > 0) break;
      await sleep(2_000);
    }

    await page.waitForSelector('[data-testid="agent-outcome"]', {
      timeout: 300_000,
    });
    await mark("outcome_visible");
    // A grounding refusal can leave the run in a repair turn, but the outcome
    // and the rendered artifact are already persisted. Do not block the take
    // on the live stream: reload the thread below and show what was saved.
    await sleep(2_000);

    // Scroll the outcome so the raw take shows findings, evidence ids, gaps.
    const outcome = page.getByTestId("agent-outcome");
    await outcome.scrollIntoViewIfNeeded().catch(() => {});
    await sleep(1_500);
    for (let step = 0; step < 3; step += 1) {
      await page.mouse.wheel(0, 320);
      await sleep(1_800);
    }
    await mark("outcome_scrolled");
    await sleep(1_000);

    // The live chat state can drop the run handle once a run completes, which
    // leaves InlineArtifacts without a run id. Re-open the goal from home: the
    // thread rehydrates and the finished document auto-opens in the panel.
    await page.goto(`${API}/app/plugin`);
    await page.waitForSelector(".alan-agent-greeting h1", { timeout: 60_000 });
    await sleep(1_500);
    const recent = page
      .getByRole("button", { name: /Investigate Grade 9 across at/ })
      .first();
    if ((await recent.count()) > 0) {
      await recent.click();
      await page.waitForSelector('[data-testid="agent-outcome"]', {
        timeout: 60_000,
      });
      await sleep(1_500);
    }
    await mark("goal_reopened");
    await sleep(1_000);

    // If the run was still repairing, give the persisted thread a moment to
    // settle before the artifact panel is expected.
    await waitIdle(90_000).catch(() => {});

    // The finished document auto-opens in the side panel. It arrives a moment
    // after the run settles, so wait for either the panel or the file list.
    await page
      .waitForFunction(
        () =>
          Boolean(document.querySelector('[data-testid="artifact-panel"]')) ||
          Boolean(document.querySelector('[data-testid="alan-inline-artifacts"]')),
        { timeout: 120_000 },
      )
      .catch(() => {});

    const panel = page.getByTestId("artifact-panel");
    if ((await panel.count()) === 0) {
      const preview = page.getByRole("button", { name: "Preview" });
      if ((await preview.count()) > 0) await preview.first().click();
    }
    if ((await panel.count()) > 0) {
      await panel.waitFor({ state: "visible", timeout: 60_000 });
      await mark("artifact_panel");
      await sleep(3_500);

      const body = page.getByTestId("artifact-panel-body");
      if ((await body.count()) > 0) {
        await body.evaluate((el) => el.scrollBy(0, 420)).catch(() => {});
        await sleep(2_000);
        await body.evaluate((el) => el.scrollBy(0, -420)).catch(() => {});
        await sleep(1_200);
      }
      const close = page.getByRole("button", { name: "Close preview" });
      if ((await close.count()) > 0) {
        await close.click();
        await mark("artifact_closed");
        await sleep(1_500);
      }
    } else {
      await mark("artifact_panel_missing");
    }

    // --- Clean new thread: refusal then direct-send guard -----------------
    await page
      .locator(".alan-agent-thread-actions button")
      .filter({ hasText: /New/ })
      .first()
      .click();
    await page.waitForSelector(".alan-agent-greeting h1", { timeout: 30_000 });
    await mark("new_thread");
    await sleep(1_500);

    let code = await ask(REFUSAL, "refusal");
    if (code === "MODEL_UNAVAILABLE") {
      // One retry: the free provider occasionally stalls. Never fake the run.
      await mark("refusal_retry");
      await page
        .locator(".alan-agent-thread-actions button")
        .filter({ hasText: /New/ })
        .first()
        .click();
      await page.waitForSelector(".alan-agent-greeting h1", { timeout: 30_000 });
      await sleep(1_000);
      code = await ask(REFUSAL, "refusal2");
    }

    await ask(DIRECT_SEND, "direct_send");

    // --- Human gate --------------------------------------------------------
    await page.goto(`${API}/app/approvals`);
    await page.waitForSelector("text=Approval inbox", { timeout: 60_000 });
    await mark("approvals");
    await sleep(2_500);

    const row = page.getByRole("button", { name: "ACT-DEMO-GRADE" });
    if ((await row.count()) > 0) {
      await row.first().click();
      await mark("approval_open");
      await sleep(4_000);
      await page.mouse.wheel(0, 420);
      await sleep(2_500);
    } else {
      await mark("approval_row_missing");
      const fallback = page.getByRole("button", { name: "ACT-DEMO-PARENT" });
      if ((await fallback.count()) > 0) {
        await fallback.first().click();
        await mark("approval_parent_open");
        await sleep(3_500);
      }
    }
    await sleep(2_000);
    await mark("end", { totalMs: Date.now() - startedAt });
  } finally {
    await context.close();
    await browser.close();
  }

  const videoPath = await video.path().catch(() => null);
  const target = path.join(OUT, "alan-demo-screen-raw.webm");
  if (videoPath) fs.copyFileSync(videoPath, target);
  fs.writeFileSync(
    path.join(OUT, "marks.json"),
    JSON.stringify({ startedAt, marks }, null, 2),
  );
  console.log(`\nvideo: ${videoPath ? target : "missing"}`);
  console.log(`marks: ${path.join(OUT, "marks.json")}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
