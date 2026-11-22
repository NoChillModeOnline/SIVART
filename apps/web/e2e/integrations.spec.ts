import type { Page } from "@playwright/test";
import { expect, signedIn, test } from "./fixtures";

const unique = (label: string) => `${label} ${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

async function openIntegrations(page: Page): Promise<void> {
  await signedIn(page);
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Integrations" }).click();
  await expect(page.getByRole("heading", { name: "Integrations" })).toBeVisible();
}

async function addDemo(page: Page, label: string): Promise<void> {
  await page.getByLabel("Demo account name").fill(label);
  await page.getByRole("button", { name: "Add demo account" }).click();
  await expect(page.getByRole("listitem", { name: `Account ${label}`, exact: true })).toBeVisible();
}

test.describe("integrations", () => {
  test("neither provider is set up on the throwaway stack: setup steps, no sign-in form", async ({ page }) => {
    await openIntegrations(page);
    const outlook = page.getByLabel("Connect Outlook account", { exact: true });
    const google = page.getByLabel("Connect Google account", { exact: true });
    await expect(outlook.getByText(/OUTLOOK_CLIENT_ID/)).toBeVisible();
    await expect(google.getByText(/GOOGLE_CALENDAR_CLIENT_ID/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Connect Outlook account" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Connect Google account" })).toHaveCount(0);
  });

  test("two demo accounts are separate rows; calendars switch; disconnect one", async ({ page }, info) => {
    const a = unique("Sandbox A");
    const b = unique("Sandbox B");
    await openIntegrations(page);
    await addDemo(page, a);
    await addDemo(page, b);

    const rowA = page.getByRole("listitem", { name: `Account ${a}`, exact: true });
    const rowB = page.getByRole("listitem", { name: `Account ${b}`, exact: true });
    await expect(rowA.getByText("Demo", { exact: true })).toBeVisible();
    await expect(rowB.getByText("Not loaded yet")).toBeVisible();

    // Opening the calendar loads this month for every account, which lists their calendars.
    const nav = page.getByRole("navigation", { name: "Primary" });
    await nav.getByRole("link", { name: "Calendar", exact: true }).click();
    await expect(page.getByRole("grid")).toBeVisible();
    await expect(page.getByRole("gridcell").filter({ hasText: "Team standup" }).first()).toBeVisible();
    await nav.getByRole("link", { name: "Integrations" }).click();

    await rowA.getByRole("button", { name: "Calendars" }).click();
    const sw = rowA.getByRole("switch", { name: "Show calendar Birthdays" });
    await expect(sw).toHaveAttribute("aria-checked", "false");
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", "true");
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", "false");

    await page.screenshot({ path: info.outputPath("integrations.png"), fullPage: true });

    await rowA.getByRole("button", { name: "Disconnect" }).click();
    await rowA.getByRole("button", { name: "Yes, disconnect" }).click();
    await expect(rowA).toHaveCount(0);
    await expect(rowB).toBeVisible();
    await page.reload();
    await expect(page.getByRole("listitem", { name: `Account ${b}`, exact: true })).toBeVisible();
    await expect(page.getByRole("listitem", { name: `Account ${a}`, exact: true })).toHaveCount(0);
  });

  test("a hostile account label is shown as text and runs nothing", async ({ page }) => {
    const label = `<img src=x onerror="window.__pwned=1"> ${unique("evil")}`;
    await openIntegrations(page);
    await addDemo(page, label);
    await expect(page.getByText(label, { exact: true })).toBeVisible();
    await expect(page.locator("main img")).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
  });
});
