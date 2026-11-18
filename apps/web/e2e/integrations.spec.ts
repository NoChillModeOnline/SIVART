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
  test("Outlook is not set up on the throwaway stack: setup steps, no sign-in form", async ({ page }) => {
    await openIntegrations(page);
    const setup = page.getByRole("region", { name: "Outlook setup" });
    await expect(setup.getByText("Outlook sign-in is not set up yet")).toBeVisible();
    await expect(setup.getByText(/OUTLOOK_CLIENT_ID/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign in with Microsoft" })).toHaveCount(0);
    await expect(page.getByText("Set up Outlook sign-in first")).toBeVisible();
  });

  test("two demo accounts are separate rows with a Demo badge; sync, then remove one", async ({ page }, info) => {
    const a = unique("Sandbox A");
    const b = unique("Sandbox B");
    await openIntegrations(page);
    await addDemo(page, a);
    await addDemo(page, b);

    const rowA = page.getByRole("listitem", { name: `Account ${a}`, exact: true });
    const rowB = page.getByRole("listitem", { name: `Account ${b}`, exact: true });
    await expect(rowA.getByText("Demo", { exact: true })).toBeVisible();
    await expect(rowB.getByText("Demo", { exact: true })).toBeVisible();
    await expect(rowA.getByText("Never synced")).toBeVisible();

    // Sync one: it says how it ended, and the other is untouched.
    await rowA.getByRole("button", { name: "Sync now" }).click();
    await expect(rowA.getByRole("status").filter({ hasText: /Synced \d+ events?\./ })).toBeVisible();
    await expect(rowA.getByText("Never synced")).toHaveCount(0);
    await expect(rowB.getByText("Never synced")).toBeVisible();

    // Its calendars appear after that first sync and can be switched off and on again.
    await rowA.getByRole("button", { name: "Calendars" }).click();
    const sw = rowA.getByRole("switch").first();
    await expect(sw).toHaveAttribute("aria-checked", /^(true|false)$/);
    const before = await sw.getAttribute("aria-checked");
    const flipped = before === "true" ? "false" : "true";
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", flipped);
    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", before ?? "");

    await page.screenshot({ path: info.outputPath("integrations.png"), fullPage: true });

    // Removing asks first; B is left alone.
    await rowA.getByRole("button", { name: "Remove" }).click();
    await rowA.getByRole("button", { name: "Yes, remove" }).click();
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
