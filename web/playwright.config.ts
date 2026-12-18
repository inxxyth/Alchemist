import { defineConfig } from "@playwright/test";

// P5.18 smoke suite. Requires the local synthetic review stack from
// docs/planning/alan/evidence/phase-5.md:
//   - production app shell: Vite on http://127.0.0.1:5173/enterprise-app.html
//   - review backend: FastAPI on http://127.0.0.1:8000
//   - signed synthetic launcher on http://127.0.0.1:5199
// No real student data, secrets, external model calls or live connectors.
export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [["list"]],
  use: {
    baseURL: process.env.ALAN_REVIEW_URL ?? "http://127.0.0.1:5199",
    viewport: { width: 1400, height: 900 },
    trace: "retain-on-failure",
  },
});
