import { expect, test } from "@playwright/test";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page } from "@playwright/test";

// ALAN-1 Day 18 — the plugin inside a host iframe.
//
// The mock host is `fixtures/host/mock_host.html`, served by intercepting
// `/mock-host` on our own origin. It frames `/app/plugin?embed=1`, posts the
// signed assertion it was handed, applies a host role, resizes and closes.
//
// The assertion is signed here with the same wire format as
// `auth_gibbon.sign_payload` (sorted compact JSON, base64url, HMAC-SHA256).
// The secret comes from the environment (the demo default is the same fixture
// value the Python suites use); no real credential is in this file.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const SECRET =
  process.env.MSOE_SYNTHETIC_SHARED_SECRET ?? "msoe-synthetic-hmac-2026-dev";
const SCHOOL = "default";
const HERE = dirname(fileURLToPath(import.meta.url));
const MOCK_HOST = readFileSync(
  join(HERE, "../../fixtures/host/mock_host.html"),
  "utf8",
);

function base64url(value: Buffer): string {
  return value
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

/** Python `json.dumps(..., separators=(",", ":"), sort_keys=True)`. */
function canonicalJson(claims: Record<string, unknown>): string {
  const keys = Object.keys(claims).sort();
  const body = keys
    .map((key) => `${JSON.stringify(key)}:${JSON.stringify(claims[key])}`)
    .join(",");
  return `{${body}}`;
}

function assertion(role: string): string {
  const payload = base64url(
    Buffer.from(
      canonicalJson({
        typ: "assertion",
        person_id: `PW-${Date.now().toString(36)}`,
        role,
        school_id: SCHOOL,
        ts: Math.floor(Date.now() / 1000),
        nonce: Math.random().toString(16).slice(2).padEnd(16, "0"),
      }),
      "utf8",
    ),
  );
  const signature = base64url(
    createHmac("sha256", SECRET).update(payload).digest(),
  );
  return `${payload}.${signature}`;
}

async function serveMockHost(page: Page, hostOrigin: string) {
  await page.route(`${hostOrigin}/mock-host**`, (route) =>
    route.fulfill({ status: 200, contentType: "text/html", body: MOCK_HOST }),
  );
}

async function openHost(
  page: Page,
  role: string,
  hostOrigin = API,
  frameOrigin = API,
) {
  await serveMockHost(page, hostOrigin);
  await page.addInitScript(
    ({ launch, hostRole }) => {
      (window as unknown as Record<string, unknown>).__ALCHEMIST_LAUNCH__ =
        launch;
      (window as unknown as Record<string, unknown>).__ALCHEMIST_ROLE__ = hostRole;
    },
    { launch: assertion(role), hostRole: role },
  );
  await page.goto(
    `${hostOrigin}/mock-host?origin=${encodeURIComponent(frameOrigin)}`,
  );
}

function pluginFrame(page: Page) {
  return page.frames().find((frame) => frame.url().includes("/app/plugin"));
}

test.describe("host iframe", () => {
  test("signed launch renders the plugin with no frame escape and no error", async ({
    page,
  }) => {
    const errors: string[] = [];
    page.on("console", (message) => {
      if (message.type() !== "error") return;
      const text = message.text();
      // The first /me is a legitimate 401 before the assertion is exchanged.
      if (/401|Unauthorized|favicon/i.test(text)) return;
      errors.push(text);
    });
    page.on("pageerror", (error) => errors.push(String(error)));

    await openHost(page, "Teacher");
    const frame = page.frameLocator("#frame");
    await expect(frame.getByTestId("alan-plugin")).toBeVisible();
    await expect(frame.getByTestId("alan-overview")).toBeVisible();

    // No frame escape: the plugin exists only inside the iframe.
    await expect(page.getByTestId("alan-plugin")).toHaveCount(0);

    // The session role came from the signed token, not from the page.
    const me = await page.request.get(`${API}/api/v1/me`);
    expect(me.status()).toBe(200);
    const body = await me.json();
    expect(body.user.role).toBe("teacher");
    expect(body.role_source).toBe("host");
    expect(body.host_role).toBe("Teacher");

    // The bridge reported a height to the host and the host applied it.
    await expect
      .poll(
        async () =>
          page.evaluate(
            () =>
              (
                (window as unknown as { __ALCHEMIST_EVENTS__: { type: string }[] })
                  .__ALCHEMIST_EVENTS__ ?? []
              ).filter((event) => event.type === "alchemist:resize").length,
          ),
        { timeout: 20_000 },
      )
      .toBeGreaterThan(0);

    // Theme arrived as a CSS variable, never as inline script or HTML.
    const inner = pluginFrame(page);
    expect(inner).toBeTruthy();
    await expect
      .poll(
        async () =>
          inner!.evaluate(() =>
            getComputedStyle(document.documentElement)
              .getPropertyValue("--host-mode")
              .trim(),
          ),
        { timeout: 20_000 },
      )
      .toBe("light");

    expect(errors).toEqual([]);
  });

  test("embed=1 hides the host chrome and close hands control back", async ({
    page,
  }) => {
    await openHost(page, "Teacher");
    const frame = page.frameLocator("#frame");
    await expect(frame.getByTestId("alan-plugin")).toBeVisible();

    await expect(frame.locator(".sidebar")).toHaveCount(0);
    await expect(frame.locator(".topbar")).toHaveCount(0);

    await frame.getByTestId("alan-host-close").click();
    await expect(page.locator("#frame")).toBeHidden();
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (
              (window as unknown as { __ALCHEMIST_EVENTS__: { type: string }[] })
                .__ALCHEMIST_EVENTS__ ?? []
            ).some((event) => event.type === "alchemist:close"),
        ),
      )
      .toBe(true);
  });

  test("an unmapped host role renders the least-privilege view", async ({
    page,
  }) => {
    await openHost(page, "Counselor");
    const frame = page.frameLocator("#frame");
    await expect(frame.getByTestId("alan-plugin")).toBeVisible();

    await expect(frame.getByTestId("alan-host-unmapped")).toBeVisible();
    await expect(frame.getByTestId("alan-host-card")).toContainText("guest");
    await expect(frame.getByTestId("alan-host-card")).toContainText(
      "Least privilege (unmapped)",
    );

    const me = await page.request.get(`${API}/api/v1/me`);
    const body = await me.json();
    expect(body.user.role).toBe("guest");
    expect(body.role_source).toBe("default");
    expect(body.permissions).toEqual(["chat"]);
  });

  test("a resize keeps composer state and never scrolls horizontally", async ({
    page,
  }) => {
    await openHost(page, "Teacher");
    const frame = page.frameLocator("#frame");
    await expect(frame.getByTestId("alan-plugin")).toBeVisible();
    await frame.getByRole("tab", { name: "Alan", exact: true }).click();
    await frame.getByRole("button", { name: "New conversation", exact: true }).click();

    const composer = frame.getByTestId("alan-composer").locator("textarea");
    await expect(composer).toBeEnabled();
    await composer.fill("Draft that must survive a resize");
    const inner = pluginFrame(page);
    expect(inner).toBeTruthy();

    await page.getByRole("button", { name: "Resize 360" }).click();
    await expect
      .poll(async () => inner!.evaluate(() => window.innerWidth))
      .toBe(360);
    await expect(composer).toHaveValue("Draft that must survive a resize");
    expect(await inner!.evaluate(() => document.documentElement.scrollWidth))
      .toBeLessThanOrEqual(361);

    await page.getByRole("button", { name: "Resize 1024" }).click();
    await expect
      .poll(async () => inner!.evaluate(() => window.innerWidth))
      .toBe(1024);
    await expect(composer).toHaveValue("Draft that must survive a resize");
  });

  test("a non-listed ancestor is refused by CSP and cannot drive the bridge", async ({
    page,
  }) => {
    // The frame origin is listed for 127.0.0.1; the parent is localhost, which
    // is deliberately not in the manifest. The browser must refuse the frame.
    // The response names the listed ancestors and not the hostile parent.
    const response = await page.request.get(`${API}/app/plugin?embed=1`);
    const csp = response.headers()["content-security-policy"] ?? "";
    expect(csp).toContain("frame-ancestors");
    expect(csp).toContain("http://127.0.0.1:8000");
    expect(csp).not.toContain("http://localhost:8000");
    expect(csp).not.toContain("*");

    await openHost(page, "Teacher", "http://localhost:8000", API);
    await page.waitForTimeout(1500);

    // The browser refused the frame: it never committed the plugin document,
    // so no bridge message was ever delivered.
    expect(pluginFrame(page)).toBeUndefined();
    expect(
      await page.evaluate(
        () =>
          (
            (window as unknown as { __ALCHEMIST_EVENTS__?: unknown[] })
              .__ALCHEMIST_EVENTS__ ?? []
          ).length,
      ),
    ).toBe(0);
  });
});
