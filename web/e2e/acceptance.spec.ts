import { expect, test, type Page } from "@playwright/test";

async function openSurface(page: Page, href: string) {
  await page.goto("/", { waitUntil: "networkidle" });
  await expect
    .poll(() => page.frames().some((item) => item.url().includes("enterprise-app.html")))
    .toBe(true);
  const frame = page.frames().find((item) => item.url().includes("enterprise-app.html"));
  if (!frame) throw new Error("production app frame did not load");
  await expect(frame.locator("[data-greeting]")).toContainText("Principal");
  await frame.locator(`nav a[href="${href}"]`).click();
  await expect(frame.locator("main")).not.toContainText("isn't connected yet");
  return frame;
}

test.describe("Alan acceptance critical paths", () => {
  test("principal reads Today and reaches the approval-gated queue", async ({ page }) => {
    const today = await openSurface(page, "#/today");
    await expect(today.locator("h1")).toBeVisible();
    await expect(today.locator("main")).toContainText(/Live today/i);
    await expect(today.locator("main")).not.toContainText("NO_EVIDENCE");

    const queue = await openSurface(page, "#/work-queue");
    await expect(queue.locator("main")).toContainText("Work Queue & Approvals");
    await expect(queue.locator("main")).toContainText("Alan reads and proposes");
    // Nothing is executed automatically on load; actions require explicit clicks.
    await expect(queue.getByRole("button", { name: /^Execute/ })).toHaveCount(0);
  });

  test("admin sees honest compliance status and aggregate-only group view", async ({ page }) => {
    const admin = await openSurface(page, "#/connect-admin");
    await admin.getByRole("tab", { name: "Compliance" }).click();
    await expect(admin.locator("main")).toContainText("not_certified");
    await admin.getByRole("tab", { name: "Group console" }).click();
    await expect(admin.locator("main")).toContainText("aggregate only");
  });

  test("library skill detail and graph forget flow remain read-only", async ({ page }) => {
    const library = await openSurface(page, "#/library");
    await library.getByRole("button", { name: "Open skill" }).first().click();
    await expect(library.locator(".alan-library-detail")).toContainText("Evals");

    const graph = await openSurface(page, "#/graph-memory");
    await graph.getByRole("tab", { name: "Forget / erasure" }).click();
    await expect(graph.locator("main")).toContainText("Nothing is deleted immediately");
  });
});
