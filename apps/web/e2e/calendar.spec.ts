import { expect, signedIn, test } from "./fixtures";

test("two demo accounts show together by month, stay separate through prep and disconnect", async ({ page }, info) => {
  await signedIn(page);
  const nav = page.getByRole("navigation", { name: "Primary" });
  await nav.getByRole("link", { name: "Integrations" }).click();
  const suffix = Date.now().toString(36);
  const labels = [`Calendar A ${suffix}`, `Calendar B ${suffix}`] as const;
  for (const label of labels) {
    await page.getByLabel("Demo account name").fill(label);
    await page.getByRole("button", { name: "Add demo account" }).click();
    await expect(page.getByRole("listitem", { name: `Account ${label}`, exact: true })).toBeVisible();
  }

  await nav.getByRole("link", { name: "Calendar", exact: true }).click();
  const grid = page.getByRole("grid");
  await expect(grid).toBeVisible();
  await expect(grid.getByRole("gridcell").filter({ hasText: "Team standup" }).first()).toBeVisible();
  // Select a day with the demo standup (weekdays) and check both accounts' copies.
  const events = page.getByRole("list", { name: "Events" });
  await grid.getByRole("gridcell").filter({ hasText: "Team standup" }).first().click();
  for (const label of labels) {
    const standup = events.getByRole("listitem").filter({ hasText: label }).filter({ hasText: "Team standup" });
    await expect(standup.first()).toBeVisible();
    await expect(standup.first().getByRole("link", { name: "Join meeting" })).toHaveAttribute("href", /^https:\/\//);
  }
  await page.screenshot({ path: info.outputPath("calendar.png"), fullPage: true });

  await page.getByRole("button", { name: "Prepare", exact: true }).click();
  await expect(page).toHaveURL(/#\/runs\//);
  const report = page.getByRole("listitem").filter({ hasText: "report.md" });
  await report.getByRole("button", { name: "View" }).click();
  for (const label of labels) await expect(report.locator("pre")).toContainText(label);

  await nav.getByRole("link", { name: "Calendar", exact: true }).click();
  const title = page.getByRole("heading", { level: 2 }).first();
  const before = await title.textContent();
  await page.getByRole("button", { name: "Next month" }).click();
  await expect(title).not.toHaveText(before ?? "");
  await expect(grid).toBeVisible();

  await nav.getByRole("link", { name: "Integrations" }).click();
  const row = page.getByRole("listitem", { name: `Account ${labels[0]}`, exact: true });
  await row.getByRole("button", { name: "Disconnect" }).click();
  await row.getByRole("button", { name: "Yes, disconnect" }).click();
  await expect(row).toHaveCount(0);
  await nav.getByRole("link", { name: "Calendar", exact: true }).click();
  const accounts = page.getByRole("list", { name: "Accounts" });
  await expect(accounts.getByText(labels[1], { exact: true })).toBeVisible();
  await expect(accounts.getByText(labels[0], { exact: true })).toHaveCount(0);
});
