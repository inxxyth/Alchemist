import { expect, test, type Page } from "@playwright/test";

// Agentic Alan v3 replaced the tabbed Overview with the agent-first shell.
// Existing school routes remain Workbench destinations and are still checked.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

const EXISTING_ROUTES: { path: string; heading: RegExp }[] = [
  { path: "/app/", heading: /Operations dashboard/ },
  { path: "/app/attendance", heading: /^Attendance$/ },
  { path: "/app/clinic", heading: /^Clinic$/ },
  { path: "/app/compliance", heading: /^Compliance$/ },
  { path: "/app/grading", heading: /^Grading desk$/ },
  { path: "/app/curriculum", heading: /^Curriculum$/ },
  { path: "/app/substitutes", heading: /^Substitutes$/ },
  { path: "/app/approvals", heading: /Approval inbox/ },
  { path: "/app/audit", heading: /Audit log/ },
  { path: "/app/graph", heading: /Knowledge graph/ },
];

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
}

async function openPlugin(page: Page): Promise<void> {
  await signIn(page);
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
}

test("plugin renders the agent home, not the removed card dashboard", async ({
  page,
}) => {
  await openPlugin(page);
  await expect(page.getByRole("main", { name: "Veylora agent home" })).toBeVisible();
  await expect(page.getByTestId("agent-composer")).toBeVisible();
  await expect(
    page.getByRole("textbox", { name: "How can I help you today?" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Chat", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByRole("button", { name: "Cowork", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Pulse" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Workbench" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: /approve|execute|send email|send notice/i }),
  ).toHaveCount(0);
  // The old Overview card surface is gone.
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveCount(0);
  await expect(page.getByTestId("alan-overview")).toHaveCount(0);
});

test("Workbench is a drawer of existing links, never an iframe", async ({
  page,
}) => {
  await openPlugin(page);
  await page.getByRole("button", { name: "Workbench" }).click();
  const drawer = page.getByRole("dialog", { name: "Workbench" });
  await expect(drawer).toBeVisible();
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(drawer.getByRole("link", { name: "Approvals" }).first()).toBeVisible();
  await page.getByRole("button", { name: "Close" }).click();
  await expect(drawer).toHaveCount(0);
});

test("/chat renders the same standalone agent shell", async ({ page }) => {
  await signIn(page);
  await page.goto(`${API}/app/chat`);
  await expect(page.getByTestId("alan-chat")).toBeVisible();
  await expect(page.getByRole("main", { name: "Veylora agent home" })).toBeVisible();
  await expect(page.getByTestId("agent-composer")).toBeVisible();
});

test("existing school routes remain reachable", async ({ page }) => {
  await signIn(page);
  for (const route of EXISTING_ROUTES) {
    await page.goto(`${API}${route.path}`);
    await expect(page.getByRole("heading", { name: route.heading }).first())
      .toBeVisible();
  }
});
