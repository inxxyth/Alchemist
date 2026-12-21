import { expect, test, type Page } from "@playwright/test";

const SURFACES = [
  { label: "Today", href: "#/today", heading: /LIVE TODAY/i },
  { label: "Ask & Work", href: "#/ask-work", heading: /ASK & WORK/i },
  { label: "Investigate", href: "#/investigate", heading: /Investigation Canvas/i },
  { label: "Work queue", href: "#/work-queue", heading: /WORK QUEUE & APPROVALS/i },
  { label: "Skill Library", href: "#/library", heading: /LIBRARY & SKILLS/i },
  { label: "Graph & memory", href: "#/graph-memory", heading: /GRAPH & MEMORY/i },
  { label: "Connect & admin", href: "#/connect-admin", heading: /CONNECT & ADMIN/i },
];

async function openWorkspace(page: Page) {
  await page.goto("/", { waitUntil: "networkidle" });
  await expect
    .poll(() => page.frames().some((item) => item.url().includes("enterprise-app.html")))
    .toBe(true);
  const appFrame = page.frames().find((item) => item.url().includes("enterprise-app.html"));
  expect(appFrame).toBeTruthy();
  if (!appFrame) throw new Error("production app frame did not load");
  await expect(appFrame.locator("nav a")).toHaveCount(7);
  await expect(appFrame.locator("[data-greeting]")).toContainText("Principal");
  return appFrame;
}

async function openSurface(page: Page, href: string) {
  const frame = page.frames().find((item) => item.url().includes("enterprise-app.html"));
  if (!frame) throw new Error("production app frame did not load");
  await frame.locator(`nav a[href="${href}"]`).click();
  await expect(frame.locator("main")).not.toContainText("isn't connected yet");
  return frame;
}

test.describe("Alan production workspace smoke", () => {
  test("all seven surfaces render authenticated with no unconnected fallback", async ({ page }) => {
    const failures: string[] = [];
    page.on("response", (response) => {
      const url = new URL(response.url());
      if (response.status() >= 500 && !url.pathname.endsWith("/marketplace/packs")) {
        failures.push(`${response.status()} ${url.pathname}`);
      }
      if (response.status() === 404 && url.pathname.startsWith("/api/enterprise/v1/")) {
        failures.push(`404 ${url.pathname}`);
      }
    });
    page.on("pageerror", (error) => failures.push(`pageerror ${error.message}`));

    await openWorkspace(page);
    for (const surface of SURFACES) {
      const current = await openSurface(page, surface.href);
      await expect(current.locator("main")).toContainText(surface.heading);
      await expect(current.locator("[data-unavailable-reason]")).toHaveCount(0);
    }
    expect(failures).toEqual([]);
  });

  test("connected surfaces load read-only data and advanced views are reachable", async ({ page }) => {
    await openWorkspace(page);

    const library = await openSurface(page, "#/library");
    await expect(library.locator("h1")).toContainText("Skills, templates and marketplace");
    const openButtons = library.getByRole("button", { name: "Open skill" });
    await expect(openButtons.first()).toBeVisible();
    await openButtons.first().click();
    await expect(library.locator(".alan-library-detail")).toBeVisible();
    await expect(library.locator(".alan-library-detail")).toContainText("Evals");
    await expect(library.locator(".alan-library-detail")).toContainText("Versions");

    const graph = await openSurface(page, "#/graph-memory");
    await graph.getByRole("tab", { name: "Memory stores" }).click();
    await expect(graph.locator(".alan-gm-store-list [data-store]")).toHaveCount(5);
    await graph.getByRole("tab", { name: "Forget / erasure" }).click();
    await expect(graph.locator("main")).toContainText("Nothing is deleted immediately");

    const connectorResponse = page.waitForResponse(
      (response) => new URL(response.url()).pathname === "/api/enterprise/v1/admin/connectors",
    );
    const admin = await openSurface(page, "#/connect-admin");
    await expect(admin.locator("main")).toContainText("Access matrix and standing rules");
    await admin.getByRole("tab", { name: "Group console" }).click();
    await expect(admin.locator("main")).toContainText("aggregate only");
    await admin.getByRole("tab", { name: "Connectors" }).click();
    const response = await connectorResponse;
    expect(response.ok()).toBe(true);
    const { connectors } = await response.json() as {
      connectors: { connector_id: string; status: string }[];
    };
    expect(Array.isArray(connectors)).toBe(true);
    await expect(admin.locator("[data-connectors-provisioned]")).toHaveAttribute(
      "data-connectors-provisioned", String(connectors.length > 0),
    );
    const connectorRows = admin.locator("[data-connector-id]");
    await expect(connectorRows).toHaveCount(connectors.length);
    for (const connector of connectors) {
      await expect(admin.locator(`[data-connector-id="${connector.connector_id}"]`)).toHaveAttribute(
        "data-connector-status", connector.status,
      );
    }
    await admin.getByRole("tab", { name: "Advanced views" }).click();
    await expect(admin.locator("main")).toContainText("Advisory only");
    await admin.getByRole("tab", { name: "Voice & ingestion" }).click();
    await expect(admin.locator("main")).toContainText("Document");
    await admin.getByRole("tab", { name: "Parent inbox" }).click();
    await expect(admin.locator("main")).toContainText("never sent directly");
    await admin.getByRole("tab", { name: "GCC & residency" }).click();
    await expect(admin.locator("main")).toContainText("not-provisioned");
    await admin.getByRole("tab", { name: "Local inference" }).click();
    await expect(admin.locator('[data-provisioned="false"]')).toBeVisible();
  });

  test("keyboard, landmarks and form labels stay accessible on every surface", async ({ page }) => {
    const frame = await openWorkspace(page);
    await expect(frame.locator(".alan-app-skip-link")).toHaveAttribute("href", "#alan-app-main");
    await expect(frame.locator("main#alan-app-main")).toHaveCount(1);
    await expect(frame.locator("nav")).toHaveCount(1);
    await expect(frame.locator("h1")).toHaveCount(1);

    for (const surface of SURFACES) {
      const current = await openSurface(page, surface.href);
      const issues = await current.evaluate(() => {
        const problems: string[] = [];
        const unnamed = Array.from(document.querySelectorAll("button")).filter((button) => {
          const label = (button.getAttribute("aria-label") ?? button.textContent ?? "").trim();
          return label.length === 0;
        });
        if (unnamed.length > 0) problems.push(`${unnamed.length} unnamed buttons`);
        const unlabelledFields = Array.from(
          document.querySelectorAll("input, select, textarea"),
        ).filter((field) => {
          const element = field as HTMLInputElement;
          if (element.type === "hidden") return false;
          if (element.getAttribute("aria-label") || element.getAttribute("aria-labelledby")) return false;
          if (element.closest("label")) return false;
          const id = element.getAttribute("id");
          return !id || !document.querySelector(`label[for="${CSS.escape(id)}"]`);
        });
        if (unlabelledFields.length > 0) {
          problems.push(
            `${unlabelledFields.length} unlabelled fields: ${unlabelledFields
              .map((el) => el.getAttribute("name") ?? el.tagName)
              .join(",")}`,
          );
        }
        if (!["en", "ar"].includes(document.documentElement.lang)) {
          problems.push("html lang missing");
        }
        return problems;
      });
      expect(issues, surface.label).toEqual([]);
    }
  });

  test("Arabic RTL and mobile layouts do not overflow horizontally", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const initial = await openWorkspace(page);
    await initial.locator(".alan-app-lang-toggle").click();
    await expect(initial.locator("html")).toHaveAttribute("dir", "rtl");
    await expect(initial.locator("html")).toHaveAttribute("lang", "ar");
    await expect(initial.locator(".alan-app-brand-name")).toHaveText("ALAN");

    for (const surface of SURFACES) {
      const current = await openSurface(page, surface.href);
      const overflow = await current.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }));
      expect(overflow.scrollWidth, `${surface.label} RTL mobile overflow`).toBeLessThanOrEqual(
        overflow.innerWidth + 2,
      );
      await expect(current.locator("main")).not.toContainText("isn't connected yet");
    }
    await page.screenshot({ path: "test-results/arabic-mobile-surfaces.png", fullPage: false });
  });
});
