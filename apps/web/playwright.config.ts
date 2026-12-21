import { defineConfig } from "@playwright/test";

// Drives an installed Chrome (CI runners ship it), so no browser download is needed. Set
// E2E_CHANNEL=msedge to use Edge instead. The stack under test is started by global-setup.ts.
export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  // One worker: the tests share one throwaway stack and run in order.
  workers: 1,
  fullyParallel: false,
  // One retry everywhere: the suite shares the 240 a minute GUI request budget, and a 429 near the end of a run is a flake.
  retries: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: process.env["CI"] ? [["list"], ["github"]] : [["list"]],
  outputDir: "./test-results",
  use: {
    channel: process.env["E2E_CHANNEL"] ?? "chrome",
    headless: true,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
});
