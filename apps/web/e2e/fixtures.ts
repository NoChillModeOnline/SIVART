import { expect, test as base, type Page } from "@playwright/test";

function env(name: string): string {
  const value = process.env[name];
  if (value === undefined) throw new Error(`${name} is not set; global-setup did not run`);
  return value;
}

export const stack = {
  token: () => env("E2E_TOKEN"),
  repo: () => env("E2E_REPO"),
  outside: () => env("E2E_OUTSIDE"),
  vault: () => env("E2E_VAULT"),
  baseUrl: () => env("E2E_BASE_URL"),
};

export const test = base.extend({
  baseURL: async ({}, use) => {
    await use(stack.baseUrl());
  },
});

export { expect };

export async function signIn(page: Page, token: string = stack.token()): Promise<void> {
  await page.goto("/");
  await page.getByLabel("Owner token").fill(token);
  await page.getByRole("button", { name: "Sign in" }).click();
}

export async function signedIn(page: Page): Promise<void> {
  await signIn(page);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

/** The run's own detail card (its label is "Run <id>"), not the "Run activity" panel. */
export function runRegion(page: Page) {
  return page.getByRole("region", { name: /^Run [0-9a-f-]{36}$/ });
}

/** Starts project-status on `folder` from the Skills page and waits for the run page. */
export async function startRun(page: Page, folder: string): Promise<void> {
  await page.getByRole("link", { name: "Skills" }).click();
  await page.getByPlaceholder("Path inside an approved root").fill(folder);
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page).toHaveURL(/#\/runs\/[0-9a-f-]{36}$/);
  await expect(page.getByText("Run finished")).toBeVisible({ timeout: 30_000 });
}
