import { expect, test, type Page } from "@playwright/test";

// ALAN-1 Day 15 gate (UI half): the Overview WhatsApp card renders the inbound
// summary, the draft state and the receipt counts, offers no send/draft/approve
// control, never leaks a phone number or an address, and mirrors under Arabic.
//
// The *seeded* pending-approval and receipt transitions are pinned at the data
// layer by test_alan_whatsapp.py (one approval, zero outbox, SENT->DELIVERED->
// READ); this spec pins the read-only rendering contract on the live demo.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

async function signIn(page: Page): Promise<void> {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
}

async function openOverview(page: Page): Promise<void> {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);
  await expect(page.getByTestId("alan-plugin")).toBeVisible();
}

test("the WhatsApp card is read-only and never invents data", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await openOverview(page);

  const card = page.getByTestId("alan-whatsapp");
  await expect(card).toBeVisible();
  await expect(card).toContainText("WhatsApp Business");
  await expect(card).toContainText(
    "Official WhatsApp Business Cloud API only. No unofficial bridge.",
  );
  await expect(card).toContainText(
    "Read-only: Alan cannot send, draft or approve from this card.",
  );

  // Inbound: a real count plus either previews or an explicit empty sentence.
  const inbound = card.getByTestId("alan-whatsapp-inbound");
  await expect(inbound).toBeVisible();
  await expect(inbound).toContainText(/verified inbound/);
  const intentRows = inbound.getByTestId("alan-whatsapp-intent");
  if ((await intentRows.count()) === 0) {
    await expect(inbound).toContainText("No inbound WhatsApp messages yet.");
  } else {
    await expect(intentRows.first()).toContainText(/·/);
  }

  // Draft: either the pending state or the explicit empty sentence. Never a
  // blank panel, and never "sent".
  const draft = card.getByTestId("alan-whatsapp-draft");
  await expect(draft).toBeVisible();
  await expect(draft).toContainText(/Nothing sent yet|No WhatsApp notice is waiting/);

  // Receipts: either the four ledger statuses with an as-of, or the explicit
  // empty sentence. Never blank, and never a literal `{count}` placeholder.
  const receipts = card.getByTestId("alan-whatsapp-receipts");
  await expect(receipts).toBeVisible();
  await expect(receipts).toContainText(/Delivery receipts/);
  const emptyReceipts =
    (await receipts.getByText("No delivery receipts yet.").count()) > 0;
  if (emptyReceipts) {
    await expect(receipts).toContainText("No delivery receipts yet.");
  } else {
    for (const label of ["Sent", "Delivered", "Read", "Failed"]) {
      await expect(receipts).toContainText(label);
    }
    await expect(receipts).toContainText(/Last receipt/);
  }
  await expect(receipts).not.toContainText("{count}");

  // The whole point of the day: no control that could send, draft or approve.
  await expect(
    card.getByRole("button", { name: /send|draft|approve|submit/i }),
  ).toHaveCount(0);
  await expect(
    card.getByRole("link", { name: /send|draft|approve|submit/i }),
  ).toHaveCount(0);
  await expect(card.locator("form")).toHaveCount(0);
  await expect(card.locator("textarea")).toHaveCount(0);
  await expect(card.locator("input")).toHaveCount(0);

  // No contact data reaches the card.
  await expect(card).not.toContainText("+971");
  await expect(card).not.toContainText("@");
});

test("the WhatsApp card mirrors under Arabic", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page);
  await openOverview(page);

  await page.getByRole("button", { name: "العربية" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");

  const card = page.getByTestId("alan-whatsapp");
  await expect(card).toBeVisible();
  await expect(card).toContainText("WhatsApp للأعمال");
  await expect(card.getByTestId("alan-whatsapp-receipts")).toBeVisible();
  await expect(card.getByTestId("alan-whatsapp-draft")).toBeVisible();

  // Arabic copy is present and no control appeared with the locale change.
  await expect(
    card.getByRole("button", { name: /إرسال|اعتماد|صياغة/ }),
  ).toHaveCount(0);

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
});
