import { expect, signedIn, test } from "./fixtures";

test("two demo accounts stay separate through calendar, prep and removal", async ({ page }, info) => {
  await signedIn(page);
  const nav = page.getByRole("navigation", { name: "Primary" });
  await nav.getByRole("link", { name: "Integrations" }).click();
  const suffix = Date.now();
  const labels = ["Calendar A " + suffix, "Calendar B " + suffix] as const;
  for (const label of labels) {
    await page.getByLabel("Demo account name").fill(label);
    await page.getByRole("button", { name: "Add demo account" }).click();
    const row = page.getByRole("listitem", { name: "Account " + label, exact: true });
    await row.getByRole("button", { name: "Sync now" }).click();
    await expect(row.getByRole("status").filter({ hasText: /Synced \d+ events?\./ })).toBeVisible();
  }

  await nav.getByRole("link", { name: "Calendar", exact: true }).click();
  const events = page.getByRole("list", { name: "Upcoming events" });
  for (const label of labels) {
    const event = events.getByRole("listitem").filter({ hasText: label }).first();
    await expect(event.getByText("Demo", { exact: true })).toBeVisible();
  }
  await page.screenshot({ path: info.outputPath("calendar.png"), fullPage: true });
  await page.getByRole("button", { name: "Prepare", exact: true }).click();
  await expect(page).toHaveURL(/#\/runs\//);
  const report = page.getByRole("listitem").filter({ hasText: "report.md" });
  await report.getByRole("button", { name: "View" }).click();
  await expect(report.locator("pre")).toContainText("calendar");
  for (const label of labels) await expect(report.locator("pre")).toContainText(label);

  await nav.getByRole("link", { name: "Integrations" }).click();
  const row = page.getByRole("listitem", { name: "Account " + labels[0], exact: true });
  await row.getByRole("button", { name: "Remove", exact: true }).click();
  await row.getByRole("button", { name: "Yes, remove" }).click();
  await expect(row).toHaveCount(0);
  await nav.getByRole("link", { name: "Calendar", exact: true }).click();
  await expect(events.getByText(labels[1], { exact: true }).first()).toBeVisible();
  await expect(events.getByText(labels[0], { exact: true })).toHaveCount(0);
});
