import { expect, test, type Page } from "@playwright/test";

// ALAN-1 Day 13 gate: English is the default on a fresh load; selecting Arabic
// sets lang="ar" and dir="rtl" across the plugin, chat, artifact viewer and
// templates page; the evidence rail mirrors; an Arabic question is grounded
// with an explicit missing-Arabic clause marker or a typed refusal; and the
// layout never scrolls horizontally at 1280×800 or 360 px.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
}

async function selectArabic(page: Page): Promise<void> {
  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
}

async function openArabicAlan(page: Page): Promise<void> {
  await page.getByRole("link", { name: "آلان", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await page.getByRole("tab", { name: "آلان", exact: true }).click();
  await expect(page.getByTestId("alan-composer")).toBeVisible();
}

async function newArabicThread(page: Page): Promise<void> {
  await page.getByRole("button", { name: "محادثة جديدة" }).click();
  await expect(page.getByTestId("alan-transcript")).toContainText(
    "لا توجد رسائل بعد.",
  );
}

async function ask(page: Page, question: string): Promise<void> {
  await page.getByLabel("اسأل آلان").fill(question);
  await page.getByRole("button", { name: "إرسال", exact: true }).click();
}

test("a fresh load is English and LTR", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");

  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.getByRole("tab", { name: "Workbench" })).toBeVisible();
});

test("Arabic mirrors the plugin and renders a bilingual clause marker", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await selectArabic(page);

  // Navigation labels and the plugin tabs are Arabic.
  await expect(page.getByRole("link", { name: "لوحة المعلومات" })).toBeVisible();
  await expect(page.getByRole("link", { name: "الملفات" })).toBeVisible();
  await openArabicAlan(page);
  await expect(page.getByRole("tab", { name: "نظرة عامة" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "مساحة العمل" })).toBeVisible();

  // The evidence rail is the second grid column; RTL puts it on the left of
  // the thread column, so the layout is genuinely mirrored, not just `dir`.
  const threads = page.locator(".alan-chat-grid > section").first();
  const evidence = page.locator(".alan-chat-grid > section").nth(1);
  const threadBox = await threads.boundingBox();
  const evidenceBox = await evidence.boundingBox();
  expect(threadBox).not.toBeNull();
  expect(evidenceBox).not.toBeNull();
  expect(evidenceBox!.x).toBeLessThan(threadBox!.x);
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(1);

  // Ask an Arabic policy question: grounded, with the English caption and the
  // explicit "Arabic title not in pack" marker — never a translation.
  await newArabicThread(page);
  await ask(page, "ما هي سياسة الغياب المزمن؟");
  await expect(page.getByTestId("alan-status")).toContainText(
    /تمت الإجابة|مرفوض|توقف/,
    { timeout: 30_000 },
  );

  const clause = page.getByTestId("alan-block-clause").first();
  await expect(clause).toBeVisible();
  await expect(clause.getByTestId("alan-clause-arabic-missing")).toContainText(
    "العنوان العربي غير موجود في الحزمة",
  );
  await expect(page.getByTestId("alan-evidence")).toBeVisible();
  await expect(
    page.getByTestId("alan-evidence-clause-arabic-missing").first(),
  ).toContainText("العنوان العربي غير موجود في الحزمة");
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(1);
});

test("an ungrounded Arabic question is a localized typed refusal", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await selectArabic(page);
  await openArabicAlan(page);
  await newArabicThread(page);
  await ask(page, "ما هو الطقس اليوم؟");

  const refusal = page.getByTestId("alan-refusal").first();
  await expect(refusal).toBeVisible({ timeout: 30_000 });
  await expect(refusal).toContainText("NO_EVIDENCE");
  await expect(refusal).toContainText(/[\u0600-\u06FF]/);
  await expect(page.getByTestId("alan-block-metric")).toHaveCount(0);
});

test("artifact viewer and templates follow Arabic and fit 360 px", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await selectArabic(page);

  await page.getByRole("link", { name: "الملفات" }).click();
  await expect(page.getByTestId("alan-artifact")).toBeVisible();
  await expect(page.getByRole("button", { name: "تحديث" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 }).first()).toContainText(
    "الملفات",
  );
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(1);

  await page.getByRole("link", { name: "القوالب" }).click();
  await expect(page.getByTestId("alan-template")).toBeVisible();
  await expect(page.getByTestId("alan-template-kind")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 }).first()).toContainText(
    "القوالب",
  );
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(1);

  // The embedded panel floor: the responsive collapse must not create a
  // sideways scrollbar under Arabic.
  await page.setViewportSize({ width: 360, height: 800 });
  await expect(page.getByTestId("alan-template")).toBeVisible();
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(1);
});
