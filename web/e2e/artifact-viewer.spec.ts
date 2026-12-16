import { createHash } from "node:crypto";
import { expect, test } from "@playwright/test";

// ALAN-1 Day 10 gate: render a Teacher Studio pack, then open the artifact
// viewer and prove it agrees with the registry API — real slide count,
// citations, short SHA and a download link that returns the registered bytes.

const API = process.env.MSOE_API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.MSOE_API_KEY ?? "demo-api-key-2026";

const PLAN = {
  title: "Synthetic viewer lesson",
  subject: "Physics",
  grade: "Grade 9",
  curriculum_track: "British",
  owner: "Synthetic Teacher",
  objectives: ["Describe balanced and unbalanced forces"],
  prior_knowledge: ["Speed and distance"],
  concept: ["A net force changes motion"],
  example: ["A 2 kg cart with 4 N accelerates at 2 m/s2"],
  guided_practice: ["Label the forces on a falling ball"],
  independent_practice: ["Solve three force problems"],
  differentiation: ["Support: force diagram template"],
  assessment: ["Define net force"],
  homework: ["Complete the force worksheet"],
  citations: ["Synthetic curriculum standard S-9.3"],
  rubric: {
    max_marks: 20,
    criteria: [
      { name: "Recall force terms", max_marks: 5, keywords: ["force", "net"] },
      {
        name: "Apply F = ma",
        max_marks: 10,
        keywords: ["calculate", "acceleration"],
      },
      {
        name: "Analyse a diagram",
        max_marks: 5,
        keywords: ["analyse", "diagram"],
      },
    ],
  },
};

test.beforeEach(async ({ page }) => {
  await page.goto(`${API}/app/`);
  await page.locator("#service-key").fill(API_KEY);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("link", { name: "Veylora", exact: true })).toBeVisible();
});

test("the artifact viewer shows real counts, citations and a working download", async ({
  page,
  request,
}) => {
  const headers = { "X-API-Key": API_KEY };
  const rendered = await request.post(
    `${API}/api/v1/chat/teacher-studio/render`,
    { headers, data: PLAN },
  );
  expect(rendered.ok()).toBeTruthy();
  const body = await rendered.json();
  expect(body.status).toBe("OK");
  expect(body.alan_can_write).toBe(false);

  const pptx = body.artifacts.find(
    (item: { kind: string }) => item.kind === "PPTX",
  );
  expect(pptx).toBeTruthy();
  expect(pptx.slides).toBe(12);

  const listingResponse = await request.get(`${API}/api/v1/chat/artifacts`, {
    headers,
  });
  expect(listingResponse.ok()).toBeTruthy();
  const listing = await listingResponse.json();
  const listed = listing.artifacts.find(
    (item: { artifact_id: string }) => item.artifact_id === pptx.artifact_id,
  );
  expect(listed).toBeTruthy();
  expect(listed.slides).toBe(12);
  expect(listed.available).toBe(true);
  expect(listed.citations).toEqual(PLAN.citations);

  await page.goto(`${API}/app/artifacts`);
  const viewer = page.getByTestId("alan-artifact");
  await expect(viewer).toBeVisible();
  await expect(page.getByTestId("alan-artifact-row").first()).toBeVisible();

  // The registry is newest-first. Repeated runs legitimately register another
  // artifact with the same human filename, so select the newest match; the
  // SHA assertion below still proves it is the artifact this test created.
  const row = page
    .getByTestId("alan-artifact-row")
    .filter({ hasText: pptx.filename })
    .first();
  await expect(row).toBeVisible();
  await row.click();

  const detail = page.getByTestId("alan-artifact-detail");
  await expect(detail).toBeVisible();
  await expect(page.getByTestId("alan-artifact-counts")).toContainText(
    "12 slides",
  );
  await expect(page.getByTestId("alan-artifact-citation")).toContainText(
    PLAN.citations[0],
  );
  await expect(page.getByTestId("alan-artifact-sha")).toContainText(
    pptx.sha256.slice(0, 12),
  );
  await expect(detail).toContainText("No macros or external links.");

  const download = page.getByTestId("alan-artifact-download");
  const href = await download.getAttribute("href");
  expect(href).toBe(`/api/v1/chat/artifacts/${pptx.artifact_id}`);

  const fileResponse = await request.get(`${API}${href}`, { headers });
  expect(fileResponse.ok()).toBeTruthy();
  const bytes = await fileResponse.body();
  expect(bytes.length).toBe(pptx.bytes);
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(pptx.sha256);
});

test("the artifact page is reachable from the Workbench drawer", async ({ page }) => {
  await page.getByRole("link", { name: "Veylora", exact: true }).click();
  await page.getByRole("button", { name: "Workbench" }).click();
  const workbench = page.getByRole("dialog", { name: "Workbench" });
  const link = workbench.getByRole("link", { name: "Artifacts" });
  await expect(link).toBeVisible();
  await link.click();
  await expect(page).toHaveURL(/\/app\/artifacts$/);
  await expect(page.getByTestId("alan-artifact")).toBeVisible();
});
