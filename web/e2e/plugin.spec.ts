import { expect, test } from "@playwright/test";

// ALAN-1 gate: `/plugin` renders with Overview + Alan (and Workbench) tabs,
// `/chat` renders the standalone shell, push-to-talk renders with an honest
// status, and no existing route breaks.
//
// Day 2 wires the Alan tab to the chat spine, so the composer assertions moved
// to `chat.spec.ts`. The Overview tile values are asserted as *present*; their
// real numbers are covered by the API suite, never fabricated here.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

const EXISTING_ROUTES: { path: string; heading: RegExp }[] = [
  { path: "/app/", heading: /Operations dashboard/ },
  { path: "/app/agent", heading: /Agent run/ },
  { path: "/app/attendance", heading: /Attendance/ },
  { path: "/app/clinic", heading: /Clinic desk/ },
  { path: "/app/compliance", heading: /Compliance and safeguarding/ },
  { path: "/app/grading", heading: /Grading desk/ },
  { path: "/app/curriculum", heading: /Curriculum harmoniser/ },
  { path: "/app/substitutes", heading: /Staff leave and cover/ },
  { path: "/app/executive", heading: /Executive co-pilot/ },
  { path: "/app/sinker", heading: /Portal sinker/ },
  { path: "/app/approvals", heading: /Approval inbox/ },
  { path: "/app/audit", heading: /Audit log/ },
  { path: "/app/graph", heading: /Knowledge graph/ },
];

test.beforeEach(async ({ page }) => {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Alan", exact: true })).toBeVisible();
});

test("plugin shell renders Overview and Alan with an empty state", async ({ page }) => {
  await page.getByRole("link", { name: "Alan", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/plugin$/);

  const shell = page.getByTestId("alan-plugin");
  await expect(shell).toBeVisible();
  await expect(page.getByTestId("alan-overview")).toContainText(
    "Good morning. Here is what needs you today.",
  );

  // Tabs, Overview first.
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.getByRole("tab", { name: "Alan", exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Workbench" })).toBeVisible();

  // No invented counts: the four tiles are placeholders.
  await expect(page.getByText("Work today")).toBeVisible();
  await expect(page.getByText("Hours returned")).toBeVisible();
  // The queue is real data: a demo database may have pending approvals, so
  // the card shows either the zero sentence or the actual count. A placeholder
  // would satisfy neither.
  await expect(
    page.getByText(/Nothing is staged yet\.|\d+ waiting/),
  ).toBeVisible();

  // Every infographic is either an SVG or an explicit empty state.
  const charts = page.getByTestId("alan-infographic");
  expect(await charts.count()).toBeGreaterThan(0);

  // Alan tab: composer + push-to-talk seam. The Day 2 chat spine is wired, so
  // Send is only disabled while the draft is empty.
  await page.getByRole("tab", { name: "Alan", exact: true }).click();
  await expect(page.getByTestId("alan-composer")).toBeVisible();
  await expect(page.getByTestId("alan-composer")).toContainText(
    "Push-to-talk is available",
  );
  await expect(page.getByRole("button", { name: "Send", exact: true })).toBeDisabled();

  // Day 19: push-to-talk renders idle, names the fixture STT, and never
  // offers an approve control. The round-trip itself is `voice.spec.ts`.
  await expect(page.getByTestId("alan-voice-button")).toBeVisible();
  await expect(page.getByTestId("alan-voice-status")).toContainText(
    "Voice: Idle.",
  );
  await expect(page.getByTestId("alan-voice-note")).toContainText(
    "Synthetic transcript",
  );
  await expect(page.getByRole("button", { name: /Approve/ })).toHaveCount(0);

  // Workbench is links into the existing app, never an iframe.
  await page.getByRole("tab", { name: "Workbench" }).click();
  await expect(page.locator("iframe")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Approvals" }).first()).toBeVisible();
});

test("/chat renders the standalone shell without a Workbench tab", async ({ page }) => {
  await page.goto(`${API}/app/chat`);
  await expect(page.getByTestId("alan-chat")).toBeVisible();
  await expect(page.getByTestId("alan-overview")).toContainText(
    "Good morning. Here is what needs you today.",
  );
  await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Alan", exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Workbench" })).toHaveCount(0);
});

test("the morning brief card is read-only and agrees with the API", async ({
  page,
  request,
}) => {
  // Trigger the on-demand run first: the card must never depend on the
  // wall-clock hitting 06:30 during the test.
  const runResponse = await request.post(`${API}/api/v1/chat/briefs/run`, {
    headers: { "X-API-Key": API_KEY },
  });
  expect(runResponse.ok()).toBeTruthy();
  const run = await runResponse.json();
  expect(run.school_id).toBe("default");

  const latestResponse = await request.get(
    `${API}/api/v1/chat/briefs/latest`,
    { headers: { "X-API-Key": API_KEY } },
  );
  expect(latestResponse.ok()).toBeTruthy();
  const brief = await latestResponse.json();

  await page.getByRole("link", { name: "Alan", exact: true }).click();
  const card = page.getByTestId("alan-brief");
  await expect(card).toBeVisible();
  await expect(card).toContainText("06:30 GST");

  const lines = Array.isArray(brief.lines) ? brief.lines : [];
  if (brief.status === "NOT_YET") {
    await expect(card).toContainText("No brief yet");
  } else {
    await expect(card).toContainText("As of");
    // One element per counted line, each showing the exact number the API
    // counted. A placeholder or an invented count satisfies neither.
    await expect(card.getByTestId("alan-brief-line")).toHaveCount(lines.length);
    for (const line of lines) {
      await expect(card).toContainText(`${line.count} ${line.unit}`);
    }
    if (brief.status === "REFUSED") {
      await expect(card).toContainText("Brief refused");
    }
  }

  // Read-only: the brief card cannot send, approve, stage or navigate.
  await expect(card.getByRole("button")).toHaveCount(0);
  await expect(card.getByRole("link")).toHaveCount(0);
});

test("the welfare and data-health cards agree with the API and are read-only", async ({
  page,
  request,
}) => {
  const headers = { "X-API-Key": API_KEY };
  const welfareResponse = await request.get(
    `${API}/api/v1/chat/welfare/cases`,
    { headers },
  );
  expect(welfareResponse.ok()).toBeTruthy();
  const welfare = await welfareResponse.json();

  const healthResponse = await request.get(`${API}/api/v1/chat/data-health`, {
    headers,
  });
  expect(healthResponse.ok()).toBeTruthy();
  const health = await healthResponse.json();

  await page.getByRole("link", { name: "Alan", exact: true }).click();

  const welfareCard = page.getByTestId("alan-welfare");
  await expect(welfareCard).toBeVisible();
  await expect(welfareCard.getByTestId("alan-welfare-case")).toHaveCount(
    Array.isArray(welfare.cases) ? welfare.cases.length : 0,
  );
  if (Array.isArray(welfare.cases) && welfare.cases.length > 0) {
    const first = welfare.cases[0];
    if (first.status === "OK") {
      await expect(welfareCard).toContainText("Truancy notice cancelled");
      await expect(welfareCard).toContainText(`Clause ${first.policy.clause_number}`);
    } else {
      await expect(welfareCard).toContainText("Uncited");
    }
  }

  const healthCard = page.getByTestId("alan-data-health");
  await expect(healthCard).toBeVisible();
  await expect(healthCard.getByTestId("alan-data-health-blocker")).toHaveCount(
    Array.isArray(health.blockers) ? health.blockers.length : 0,
  );
  if (Array.isArray(health.blockers) && health.blockers.length > 0) {
    await expect(healthCard).toContainText(health.blockers[0].reason_code);
  }

  // Read-only: neither card sends, approves, stages or navigates.
  await expect(welfareCard.getByRole("button")).toHaveCount(0);
  await expect(welfareCard.getByRole("link")).toHaveCount(0);
  await expect(healthCard.getByRole("button")).toHaveCount(0);
  await expect(healthCard.getByRole("link")).toHaveCount(0);
});

test("the family shield and outreach cards agree with the API", async ({
  page,
  request,
}) => {
  const headers = { "X-API-Key": API_KEY };
  const shieldResponse = await request.get(`${API}/api/v1/chat/families/digests`, {
    headers,
  });
  expect(shieldResponse.ok()).toBeTruthy();
  const shield = await shieldResponse.json();
  const outreachResponse = await request.get(
    `${API}/api/v1/chat/attendance/outreach`,
    { headers },
  );
  expect(outreachResponse.ok()).toBeTruthy();
  const outreach = await outreachResponse.json();

  await page.getByRole("link", { name: "Alan", exact: true }).click();

  const shieldCard = page.getByTestId("alan-family-shield");
  await expect(shieldCard).toBeVisible();
  await expect(shieldCard.getByTestId("alan-family-digest")).toHaveCount(
    Array.isArray(shield.families) ? shield.families.length : 0,
  );
  if (Array.isArray(shield.families) && shield.families.length > 0) {
    await expect(shieldCard).toContainText(
      `${shield.counts.raw_alerts} raw alert`,
    );
    const first = shield.families[0];
    await expect(shieldCard).toContainText(
      first.allowed_now ? "Within the sending window" : "Held by curfew",
    );
    if (first.redaction_count > 0) {
      await expect(shieldCard).toContainText("redaction");
    }
  } else {
    await expect(shieldCard).toContainText("No undelivered family alert");
  }

  const outreachCard = page.getByTestId("alan-attendance-outreach");
  await expect(outreachCard).toBeVisible();
  if (outreach.count > 0) {
    await expect(outreachCard).toContainText("staging needs a human");
  } else {
    await expect(outreachCard).toContainText("No attendance issue");
  }

  await expect(shieldCard.getByRole("button")).toHaveCount(0);
  await expect(shieldCard.getByRole("link")).toHaveCount(0);
  await expect(outreachCard.getByRole("button")).toHaveCount(0);
  await expect(outreachCard.getByRole("link")).toHaveCount(0);
});

test("the grading moderation and portal co-sign cards agree with the API", async ({
  page,
  request,
}) => {
  const headers = { "X-API-Key": API_KEY };
  const moderationResponse = await request.get(
    `${API}/api/v1/chat/grading/moderation`,
    { headers },
  );
  expect(moderationResponse.ok()).toBeTruthy();
  const moderation = await moderationResponse.json();
  const cosignResponse = await request.get(
    `${API}/api/v1/chat/sinker/readiness`,
    { headers },
  );
  expect(cosignResponse.ok()).toBeTruthy();
  const cosign = await cosignResponse.json();

  await page.getByRole("link", { name: "Alan", exact: true }).click();

  const moderationCard = page.getByTestId("alan-grading-moderation");
  await expect(moderationCard).toBeVisible();
  const queueRows = moderationCard.getByTestId("alan-moderation-queue-row");
  await expect(queueRows).toHaveCount(5);
  const statuses = [
    "NEEDS_REVIEW",
    "READY",
    "PENDING_APPROVAL",
    "PUBLISHED",
    "REFUSED",
  ];
  for (let index = 0; index < statuses.length; index += 1) {
    await expect(queueRows.nth(index)).toContainText(
      String(moderation.queue[statuses[index]]),
    );
  }
  await expect(moderationCard).toContainText(moderation.next_action);
  await expect(moderationCard).toContainText("two-key");

  const cosignCard = page.getByTestId("alan-portal-cosign");
  await expect(cosignCard).toBeVisible();
  await expect(cosignCard.getByTestId("alan-portal-cosign-row")).toHaveCount(
    cosign.total,
  );
  await expect(cosignCard).toContainText(
    `${cosign.verified} / ${cosign.total} fields verified`,
  );
  await expect(cosignCard).toContainText(cosign.portal_target);

  // Read-only: neither card offers a publish, submit, approve or send control.
  await expect(moderationCard.getByRole("button")).toHaveCount(0);
  await expect(moderationCard.getByRole("link")).toHaveCount(0);
  await expect(cosignCard.getByRole("button")).toHaveCount(0);
  await expect(cosignCard.getByRole("link")).toHaveCount(0);
});

test("the proactive card is read-only and agrees with the API", async ({
  page,
  request,
}) => {
  // Run all four writes-nothing scans so the card does not depend on the
  // wall-clock hitting 07:30, 10:00, 15:00 or 17:00 during the test.
  for (const workflow of [
    "attendance_scan",
    "clinic_scan",
    "grading_scan",
    "end_of_day",
  ]) {
    const response = await request.post(`${API}/api/v1/chat/proactive/run`, {
      headers: { "X-API-Key": API_KEY },
      data: { workflow },
    });
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    expect(body.workflow).toBe(workflow);
    expect(body.payload.status).toBe("OK");
  }

  await page.goto(`${API}/app/plugin`);
  const card = page.getByTestId("alan-proactive");
  await expect(card).toBeVisible();
  await expect(card).toContainText("Proactive scans · today");
  await expect(card).toContainText("Attendance scan");
  await expect(card).toContainText("Clinic scan");
  await expect(card).toContainText("Grading backlog");
  await expect(card).toContainText("End-of-day wrap");
  await expect(card.getByTestId("alan-proactive-line").first()).toBeVisible();
  await expect(card.getByTestId("alan-proactive-task").first()).toBeVisible();

  // Read-only: no approve, execute or send control in the card.
  await expect(card.getByRole("button")).toHaveCount(0);
  await expect(card.getByRole("link")).toHaveCount(0);
  await expect(card).toContainText("Scans are reads");
});

test("every pre-existing route still renders under the service session", async ({ page }) => {
  for (const route of EXISTING_ROUTES) {
    await page.goto(`${API}${route.path}`);
    await expect(page.getByRole("heading", { level: 1 }).first()).toContainText(
      route.heading,
    );
  }
});
