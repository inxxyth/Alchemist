import { expect, test, type Frame, type Page } from "@playwright/test";
import { mkdirSync, statSync } from "node:fs";
import path from "node:path";

const SCREENS = path.resolve(process.cwd(), "..", "battle-test-results", "screens");
mkdirSync(SCREENS, { recursive: true });

const SURFACES = [
  {
    id: "today",
    name: "Today",
    href: "#/today",
    ready: /Live today/i,
    file: "01-today",
  },
  {
    id: "ask-work",
    name: "Ask & Work",
    href: "#/ask-work",
    ready: /Ask questions or prepare work/i,
    file: "02-ask-work",
  },
  {
    id: "investigate",
    name: "Investigate",
    href: "#/investigate",
    ready: /Investigations/i,
    file: "03-investigate",
  },
  {
    id: "work-queue",
    name: "Work queue",
    href: "#/work-queue",
    ready: /Work Queue & Approvals/i,
    file: "04-work-queue",
  },
  {
    id: "library",
    name: "Skill Library",
    href: "#/library",
    ready: /Skills, templates and marketplace/i,
    file: "05-library",
  },
  {
    id: "graph-memory",
    name: "Graph & memory",
    href: "#/graph-memory",
    ready: /What Alan knows/i,
    file: "06-graph-memory",
  },
  {
    id: "connect-admin",
    name: "Connect & admin",
    href: "#/connect-admin",
    ready: /School controls and group console/i,
    file: "07-connect-admin",
  },
] as const;

const ALLOWED_STATUS_PATHS: Record<number, string[]> = {
  401: ["/api/enterprise/v1/auth/whoami"],
  403: ["/api/enterprise/v1/group/benchmarks"],
  503: ["/api/enterprise/v1/marketplace/packs"],
};

const ALLOWED_CONSOLE =
  /^Failed to load resource: the server responded with a status of (401|403|503) \((Unauthorized|Forbidden|Service Unavailable)\)$/;

interface Monitors {
  consoleErrors: string[];
  pageErrors: string[];
  badResponses: string[];
}

function monitor(page: Page): Monitors {
  const state: Monitors = { consoleErrors: [], pageErrors: [], badResponses: [] };
  page.on("console", (message) => {
    if (message.type() === "error") state.consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => state.pageErrors.push(error.message));
  page.on("response", (response) => {
    if (response.status() < 400) return;
    const url = new URL(response.url());
    if (!url.pathname.startsWith("/api/")) return;
    state.badResponses.push(`${response.status()} ${url.pathname}`);
  });
  return state;
}

function assertMonitorClean(state: Monitors): void {
  const unexpectedResponses = state.badResponses.filter((entry) => {
    const [statusText, pathname] = entry.split(" ");
    const allowed = ALLOWED_STATUS_PATHS[Number(statusText)] ?? [];
    return !allowed.includes(pathname);
  });
  expect(unexpectedResponses, "unexpected failing API responses").toEqual([]);
  const unexpectedConsole = state.consoleErrors.filter(
    (message) => !ALLOWED_CONSOLE.test(message),
  );
  expect(unexpectedConsole, "unexpected console errors").toEqual([]);
  expect(state.pageErrors, "uncaught page errors").toEqual([]);
}

async function openWorkspace(page: Page): Promise<{ frame: Frame; state: Monitors }> {
  const state = monitor(page);
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await expect
    .poll(
      () => page.frames().some((item) => item.url().includes("enterprise-app.html")),
      { timeout: 20_000 },
    )
    .toBe(true);
  const frame = page.frames().find((item) => item.url().includes("enterprise-app.html"));
  if (!frame) throw new Error("production app frame did not load");
  await expect(frame.locator("[data-greeting]")).toContainText("Principal");
  await expect(frame.locator("nav a")).toHaveCount(7);
  return { frame, state };
}

const ARABIC_TEXT = /[\u0600-\u06FF]/;

async function gotoSurface(
  frame: Frame,
  surface: (typeof SURFACES)[number],
  ready: RegExp = surface.ready,
): Promise<void> {
  await frame.locator(`nav a[href="${surface.href}"]`).click();
  await expect(frame.locator("main")).toContainText(ready);
  await expect(frame.locator("[data-unavailable-reason]")).toHaveCount(0);
  await expect(frame.locator("main")).not.toContainText("isn't connected yet");
  await expect(frame.locator("h1")).toHaveCount(1);
}

async function toggleArabic(frame: Frame): Promise<void> {
  if ((await frame.locator("html").getAttribute("dir")) === "rtl") return;
  await frame.locator(".alan-app-lang-toggle").click();
  await expect(frame.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(frame.locator("html")).toHaveAttribute("lang", "ar");
}

async function shoot(page: Page, name: string): Promise<void> {
  const target = path.join(SCREENS, name);
  await page.screenshot({ path: target, fullPage: false });
  expect(statSync(target).size, `${name} screenshot size`).toBeGreaterThan(4000);
}

test.describe("BT-UI battle screenshots and accessibility", () => {
  test.describe.configure({ timeout: 180_000 });
  test("BT-UI-01 all seven surfaces load authenticated without fallback or bad API responses", async ({
    page,
  }) => {
    const { frame, state } = await openWorkspace(page);
    for (const surface of SURFACES) {
      await gotoSurface(frame, surface);
      const text = await frame.locator("main").innerText();
      expect(text.trim().length, surface.name).toBeGreaterThan(40);
      expect(text, surface.name).not.toContain("SURFACE_NOT_CONNECTED");
      expect(text, surface.name).not.toMatch(/\bNO_EVIDENCE\b/);
    }
    assertMonitorClean(state);
  });

  test("BT-UI-02 connected data surfaces are honest, read-only and stage forget requests", async ({
    page,
  }) => {
    const { frame, state } = await openWorkspace(page);

    await gotoSurface(frame, SURFACES[4]);
    await frame.getByRole("button", { name: "Open skill" }).first().click();
    const detail = frame.locator(".alan-library-detail");
    await expect(detail).toBeVisible();
    await expect(detail).toContainText("Evals");
    await expect(detail).toContainText("Versions");
    await expect(detail).not.toContainText("FAKE");

    await gotoSurface(frame, SURFACES[5]);
    await frame.getByRole("tab", { name: "Memory stores" }).click();
    await expect(frame.locator("main")).toContainText("Five memory stores");
    await frame.getByRole("tab", { name: "Forget / erasure" }).click();
    await expect(frame.locator("main")).toContainText("Nothing is deleted immediately");
    const inputs = frame.locator(".alan-gm-panel input");
    await expect(inputs).toHaveCount(2);
    await inputs.nth(0).fill("staff-profile-bt-ui-01");
    await inputs.nth(1).fill("right_to_erasure");
    await frame.getByRole("button", { name: "Stage erasure request" }).click();
    await expect(frame.locator("main")).toContainText(/staged|pending/i, { timeout: 10_000 });
    await expect(frame.locator("main")).not.toContainText("Deleted immediately: true");

    await gotoSurface(frame, SURFACES[6]);
    await expect(frame.locator("main")).toContainText("Access matrix and standing rules");
    await frame.getByRole("tab", { name: "Compliance" }).click();
    await expect(frame.locator("main")).toContainText("not_certified");
    await frame.getByRole("tab", { name: "Group console" }).click();
    await expect(frame.locator("main")).toContainText("aggregate only");
    await expect(frame.locator("main")).toContainText("Small cells are suppressed");
    await frame.getByRole("tab", { name: "Advanced views" }).click();
    await frame.getByRole("tab", { name: "GCC & residency" }).click();
    await expect(frame.locator("main")).toContainText("not-provisioned");
    await frame.getByRole("tab", { name: "Local inference" }).click();
    await expect(frame.locator("main")).toContainText("provisioned");
    assertMonitorClean(state);
  });

  test("BT-UI-03 landmarks, labels, keyboard, Arabic RTL mobile and clean console", async ({
    page,
  }) => {
    const { frame, state } = await openWorkspace(page);
    await expect(frame.locator(".alan-app-skip-link")).toHaveAttribute("href", "#alan-app-main");
    await expect(frame.locator("main#alan-app-main")).toHaveCount(1);
    await expect(frame.locator("nav")).toHaveCount(1);
    await expect(frame.locator("h1")).toHaveCount(1);

    for (const surface of SURFACES) {
      await gotoSurface(frame, surface);
      const issues = await frame.evaluate(() => {
        const problems: string[] = [];
        const unnamed = Array.from(document.querySelectorAll("button")).filter((button) => {
          const label = (button.getAttribute("aria-label") ?? button.textContent ?? "").trim();
          return label.length === 0;
        });
        if (unnamed.length > 0) problems.push(`${unnamed.length} unnamed buttons`);
        const unlabelled = Array.from(
          document.querySelectorAll("input, select, textarea"),
        ).filter((field) => {
          const element = field as HTMLInputElement;
          if (element.type === "hidden") return false;
          if (element.getAttribute("aria-label") || element.getAttribute("aria-labelledby")) return false;
          if (element.closest("label")) return false;
          const id = element.getAttribute("id");
          return !id || !document.querySelector(`label[for="${CSS.escape(id)}"]`);
        });
        if (unlabelled.length > 0) {
          problems.push(
            `${unlabelled.length} unlabelled fields: ${unlabelled
              .map((el) => el.getAttribute("name") ?? el.tagName)
              .join(",")}`,
          );
        }
        if (!["en", "ar"].includes(document.documentElement.lang)) {
          problems.push("html lang missing");
        }
        return problems;
      });
      expect(issues, surface.name).toEqual([]);
    }

    await gotoSurface(frame, SURFACES[0]);
    await frame.locator("h1").click();
    const focused: string[] = [];
    for (let index = 0; index < 12; index += 1) {
      await page.keyboard.press("Tab");
      const info = await frame.evaluate(() => {
        const active = document.activeElement as HTMLElement | null;
        if (!active || active === document.body) return "";
        return `${active.tagName}:${(active.textContent ?? active.getAttribute("aria-label") ?? "").trim().slice(0, 30)}`;
      });
      if (info) focused.push(info);
    }
    expect(focused.length).toBeGreaterThan(3);
    expect(focused.some((entry) => /^(A|BUTTON|INPUT|TEXTAREA|SELECT):/.test(entry))).toBe(true);

    await page.setViewportSize({ width: 390, height: 844 });
    await toggleArabic(frame);
    await expect(frame.locator(".alan-app-brand-name")).toHaveText("ALAN");
    for (const surface of SURFACES) {
      await gotoSurface(frame, surface, ARABIC_TEXT);
      const overflow = await frame.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }));
      expect(overflow.scrollWidth, `${surface.name} RTL mobile overflow`).toBeLessThanOrEqual(
        overflow.innerWidth + 2,
      );
    }
    await shoot(page, "ar-mobile-390.png");
    assertMonitorClean(state);
  });

  test("BT-UI-05 screenshots EN and AR surfaces, refusal and error states are plain language", async ({
    browser,
  }) => {
    const context = await browser.newContext({ viewport: { width: 1400, height: 900 } });
    const page = await context.newPage();
    const { frame, state } = await openWorkspace(page);
    for (const surface of SURFACES) {
      await gotoSurface(frame, surface);
      await shoot(page, `en-${surface.file}.png`);
    }
    await frame.getByRole("tab", { name: "Compliance" }).click();
    await expect(frame.locator("main")).toContainText("not_certified");
    await shoot(page, "en-07b-admin-compliance.png");
    await frame.getByRole("tab", { name: "Group console" }).click();
    await expect(frame.locator("main")).toContainText("aggregate only");
    await shoot(page, "en-07c-admin-group.png");
    await frame.getByRole("tab", { name: "Advanced views" }).click();
    await frame.getByRole("tab", { name: "GCC & residency" }).click();
    await expect(frame.locator("main")).toContainText("synthetic-not-provisioned");
    await shoot(page, "en-07d-advanced-views.png");

    await gotoSurface(frame, SURFACES[1]);
    await frame.locator("#alan-askwork-input").fill("Show me each teacher's individual performance review score from the connected records.");
    await frame.getByRole("button", { name: /^Send$/ }).click();
    await expect(frame.locator(".alan-askwork-messages")).toContainText(
      /not available|can't research|planning model is unavailable|What's missing/i,
      { timeout: 45_000 },
    );
    const refusalText = await frame.locator(".alan-askwork-messages").innerText();
    expect(refusalText).toMatch(/What you can try|What's missing|can't|unavailable/i);
    expect(refusalText).not.toMatch(/\b(NO_EVIDENCE|PLANNER_UNAVAILABLE)\b/);
    const refusalBox = await frame.locator(".alan-askwork-messages").boundingBox();
    expect(refusalBox?.height ?? 0).toBeGreaterThan(60);
    await shoot(page, "en-08-refusal.png");

    await frame.locator(".alan-app-lang-toggle").click();
    await expect(frame.locator("html")).toHaveAttribute("dir", "rtl");
    for (const surface of SURFACES) {
      await gotoSurface(frame, surface, ARABIC_TEXT);
      await shoot(page, `ar-${surface.file}.png`);
    }
    await gotoSurface(frame, SURFACES[1], ARABIC_TEXT);
    await frame.locator("#alan-askwork-input").fill("أظهر لي درجة تقييم الأداء الفردي لكل معلم من السجلات المتصلة.");
    await frame.getByRole("button", { name: /إرسال/ }).click();
    await expect(frame.locator(".alan-askwork-messages")).toContainText(
      /not available|can't research|planning model is unavailable|What's missing|غير متاح|لا أستطيع|غير متصل/i,
      { timeout: 45_000 },
    );
    const arabicRefusal = await frame.locator(".alan-askwork-messages").innerText();
    expect(arabicRefusal).not.toMatch(/\b(NO_EVIDENCE|PLANNER_UNAVAILABLE)\b/);
    await shoot(page, "ar-08-refusal.png");
    assertMonitorClean(state);
    await context.close();

    const errorContext = await browser.newContext({ viewport: { width: 1400, height: 900 } });
    const errorPage = await errorContext.newPage();
    await errorPage.route("**/api/enterprise/v1/today", async (route) => {
      await route.fulfill({
        status: 403,
        contentType: "application/json",
        body: JSON.stringify({
          status: "error",
          code: "ACL_DENIED",
          message: "Your role is not permitted to view that.",
          request_id: "req_bt_ui_error",
          missing: ["a staff role permitted to view Today"],
          next_steps: ["Ask a school administrator for the right role"],
        }),
      });
    });
    const errorState = monitor(errorPage);
    await errorPage.goto("/", { waitUntil: "domcontentloaded" });
    await expect
      .poll(
        () => errorPage.frames().some((item) => item.url().includes("enterprise-app.html")),
        { timeout: 20_000 },
      )
      .toBe(true);
    const errorFrame = errorPage.frames().find((item) =>
      item.url().includes("enterprise-app.html"),
    );
    if (!errorFrame) throw new Error("production app frame did not load for error state");
    await expect(errorFrame.locator("[data-refusal-code='ACL_DENIED']")).toBeVisible();
    const errorText = await errorFrame.locator("main").innerText();
    expect(errorText).not.toContain("ACL_DENIED");
    expect(errorText).toMatch(/role|permission/i);
    expect(errorText).not.toMatch(/\bNO_EVIDENCE\b/);
    await shoot(errorPage, "en-09-error.png");
    await errorContext.close();
    void errorState;
  });
});
