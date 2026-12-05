import { defineConfig } from "@playwright/test";

// Runs against an already-started local stack (API :8004, worker, frontend :3004) in demo mode.
// Microsoft Edge is used because the bundled Chromium cannot decode H.264, which the video preview needs.
const channel = process.env.P4_E2E_CHANNEL || "msedge";

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"], ["json", { outputFile: "test-results/results.json" }]],
  use: {
    baseURL: process.env.P4_E2E_BASE_URL || "http://localhost:3004",
    channel,
    timezoneId: "Asia/Karachi",
    locale: "en-GB",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "tablet", use: { viewport: { width: 768, height: 1024 } }, testMatch: /a11y\.spec\.ts/ },
    { name: "mobile", use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }, testMatch: /a11y\.spec\.ts/ },
  ],
});
