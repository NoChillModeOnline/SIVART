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
  test("neither provider is set up on the throwaway stack: a setup guide, no sign-in form", async ({ page }) => {
    await openIntegrations(page);
    const outlook = page.getByLabel("Connect Outlook account", { exact: true });
    const google = page.getByLabel("Connect Google account", { exact: true });
    await expect(outlook.getByRole("button", { name: "Save and continue" })).toBeVisible();
    await expect(google.getByRole("button", { name: "Save and continue" })).toBeVisible();
    await expect(outlook.getByText("https://entra.microsoft.com/")).toBeVisible();
    await expect(outlook.getByRole("link")).toHaveCount(0); // the guide names the console; it links to nothing
    await expect(page.getByRole("button", { name: "Connect Outlook account" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Connect Google account" })).toHaveCount(0);
    // The .env route is still there, behind a disclosure.
    await outlook.getByText("Prefer to use .env?").click();
    await expect(outlook.getByText(/OUTLOOK_CLIENT_ID/)).toBeVisible();
  });

  test("a wrong id is refused without saving or echoing it", async ({ page }) => {
    await openIntegrations(page);
    const google = page.getByLabel("Connect Google account", { exact: true });
    await google.getByLabel("Client ID").fill("not-a-client-id");
    await google.getByLabel("Client secret").fill("a-secret-that-must-not-come-back");
    await google.getByRole("button", { name: "Save and continue" }).click();
    await expect(google.getByText(/does not look right/)).toBeVisible();
    await expect(page.getByText("a-secret-that-must-not-come-back")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Connect Google account" })).toHaveCount(0);
  });

  test("an Outlook application id is saved from the page, turns sign-in on, and can be removed", async ({ page }) => {
    await openIntegrations(page);
    const outlook = page.getByLabel("Connect Outlook account", { exact: true });
    await outlook.getByLabel("Application (client) ID").fill("0f1e2d3c-4b5a-4968-8776-655443322110");
    await outlook.getByRole("button", { name: "Save and continue" }).click();

    // No restart: the connect form is there, and one click is all it takes.
    await expect(outlook.getByRole("button", { name: "Connect Outlook account" })).toBeVisible();
    await expect(outlook.getByLabel("Name for this account")).toHaveAttribute("placeholder", "Outlook");
    await expect(outlook.getByText(/Sign-in app saved on this computer/)).toBeVisible();

    await outlook.getByRole("button", { name: "Remove" }).click();
    await outlook.getByRole("button", { name: "Yes, remove" }).click();
    await expect(outlook.getByRole("button", { name: "Save and continue" })).toBeVisible();
    await expect(outlook.getByRole("button", { name: "Connect Outlook account" })).toHaveCount(0);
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
