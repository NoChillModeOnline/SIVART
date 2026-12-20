import type { Page } from "@playwright/test";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, signedIn, stack, test } from "./fixtures";

const DEMO = "Demo adapter: no real task system is touched.";

const unique = (label: string) => `${label} ${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

async function submit(page: Page, text: string): Promise<void> {
  await page.getByRole("link", { name: "Command" }).click();
  await page.getByLabel("What should SIVART do?").fill(text);
  await page.getByRole("button", { name: "Submit" }).click();
  await expect(page.getByRole("region", { name: "Plan preview" })).toBeVisible();
}

function nav(page: Page, name: string) {
  return page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name });
}

function approvalCard(page: Page, title: string) {
  return page.getByRole("region", { name: "Approval for fake.tasks.create" }).filter({ hasText: title });
}

async function approve(page: Page, title: string): Promise<void> {
  await nav(page, "Approvals").click();
  const card = approvalCard(page, title);
  await expect(card.getByText(/\d+[hms] .*left|\d+s left/).first()).toBeVisible();
  await expect(card.getByText("Payload hash")).toBeVisible();
  await card.getByRole("button", { name: "Approve", exact: true }).click();
  await card.getByRole("button", { name: /^Confirm approve/ }).click();
  await expect(card.getByText("approved", { exact: true })).toBeVisible();
}

test.describe("work orders", () => {
  test("full journey: command, approve, execute, verified with receipt", async ({ page }, info) => {
    const title = unique("buy milk");
    await signedIn(page);
    await submit(page, `add task: ${title}`);
    const plan = page.getByRole("region", { name: "Plan preview" });
    await expect(plan.getByText("awaiting approval")).toBeVisible();
    await expect(plan.getByText("fake.tasks.create")).toBeVisible();
    await expect(plan.getByText(/completed|created|sent/i)).toHaveCount(0);

    await approve(page, title);

    await nav(page, "Workflows").click();
    await page.getByRole("link", { name: title }).click();
    await page.getByRole("button", { name: "Execute" }).click();

    await expect(page.getByRole("region", { name: "Work order" }).getByText("completed", { exact: true })).toBeVisible();
    const receipt = page.getByRole("region", { name: "Receipt" });
    await expect(receipt.getByText(DEMO)).toBeVisible();
    await expect(receipt.getByText("fake.tasks.create", { exact: true })).toBeVisible();
    const verification = page.getByRole("region", { name: "Verification" });
    await expect(verification.getByText("passed", { exact: true })).toBeVisible();
    const history = page.getByRole("region", { name: "History" });
    await expect(history.getByText("Action completed")).toBeVisible();
    await expect(history.getByText("Verification recorded")).toBeVisible();
    await expect(history.getByText(/Status: .* to completed/)).toBeVisible();

    await page.screenshot({ path: info.outputPath("workflow-journey.png"), fullPage: true });
  });

  test("add note: nothing is written until approval, then the note is written and verified", async ({ page }) => {
    const marker = unique("note").replaceAll(" ", "-");
    const inbox = join(stack.vault(), "Inbox");
    const mine = () => readdirSync(inbox).filter((name) => name.includes(marker.slice(0, 12).toLowerCase()));
    await signedIn(page);
    await submit(page, `add note: ${marker} | first line`);
    const plan = page.getByRole("region", { name: "Plan preview" });
    await expect(plan.getByText("awaiting approval")).toBeVisible();
    await expect(plan.getByText("obsidian.write")).toBeVisible();
    expect(mine()).toHaveLength(0);

    await nav(page, "Approvals").click();
    const card = page.getByRole("region", { name: "Approval for obsidian.write" }).filter({ hasText: marker });
    await card.getByRole("button", { name: "Approve", exact: true }).click();
    await card.getByRole("button", { name: /^Confirm approve/ }).click();
    await expect(card.getByText("approved", { exact: true })).toBeVisible();
    expect(mine()).toHaveLength(0);

    await nav(page, "Workflows").click();
    await page.getByRole("link", { name: marker }).click();
    await page.getByRole("button", { name: "Execute" }).click();
    await expect(page.getByRole("region", { name: "Work order" }).getByText("completed", { exact: true })).toBeVisible();
    const receipt = page.getByRole("region", { name: "Receipt" });
    await expect(receipt.getByText("obsidian", { exact: true })).toBeVisible();
    await expect(receipt.getByText(DEMO)).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Verification" }).getByText("passed", { exact: true })).toBeVisible();

    const files = mine();
    expect(files).toHaveLength(1);
    expect(readFileSync(join(inbox, files[0] as string), "utf-8")).toBe(`# ${marker}\n\nfirst line\n`);
  });

  test("deny: the work order is denied and has no receipt", async ({ page }) => {
    const title = unique("deny me");
    await signedIn(page);
    await submit(page, `add task: ${title}`);
    await nav(page, "Approvals").click();
    const card = approvalCard(page, title);
    await card.getByRole("button", { name: "Deny" }).click();
    await expect(card.getByText("denied", { exact: true })).toBeVisible();

    await nav(page, "Workflows").click();
    await page.getByRole("link", { name: title }).click();
    // The API moves the order to denied by itself on the next read (the page polls).
    await expect(page.getByRole("region", { name: "Work order" }).getByText("denied", { exact: true })).toBeVisible();
    await expect(page.getByRole("region", { name: "Receipt" })).toHaveCount(0);
  });

  test("the same signal twice makes one work order", async ({ page }) => {
    const title = unique("once only");
    await signedIn(page);
    await submit(page, `add task: ${title}`);
    await submit(page, `add task: ${title}`);
    await nav(page, "Workflows").click();
    await expect(page.getByRole("link", { name: title })).toHaveCount(1);
  });

  test("a 2001-character text is refused with a readable message and creates nothing", async ({ page }) => {
    const marker = unique("long");
    await signedIn(page);
    await page.getByRole("link", { name: "Command" }).click();
    await page.getByLabel("What should SIVART do?").fill(`add task: ${marker} ${"x".repeat(2001)}`);
    await page.getByRole("button", { name: "Submit" }).click();
    await expect(page.getByRole("alert")).toContainText("too long (2000 characters at most)");
    await expect(page.getByRole("region", { name: "Plan preview" })).toHaveCount(0);
    await nav(page, "Workflows").click();
    await expect(page.getByRole("link", { name: new RegExp(marker) })).toHaveCount(0);
  });

  test("unsupported text is blocked with a reason", async ({ page }) => {
    await signedIn(page);
    await submit(page, unique("please do something vague"));
    const plan = page.getByRole("region", { name: "Plan preview" });
    await expect(plan.getByText("blocked", { exact: true })).toBeVisible();
    await expect(plan.getByText(/Blocked: .*add task/)).toBeVisible();
    await expect(plan.getByRole("link", { name: "Approvals" })).toHaveCount(0);
  });

  test("markup in a title is shown as text and runs nothing", async ({ page }) => {
    const marker = unique("x");
    const title = `<img src=x onerror="window.__pwned=1"> ${marker}`;
    await signedIn(page);
    await submit(page, `add task: ${title}`);
    await nav(page, "Approvals").click();
    await expect(approvalCard(page, marker).first()).toBeVisible();
    await nav(page, "Workflows").click();
    await expect(page.getByRole("link", { name: title })).toBeVisible();
    await page.getByRole("link", { name: title }).click();
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    await expect(page.locator("main img")).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as { __pwned?: number }).__pwned)).toBeUndefined();
  });

  test("cancel before approval: cancelled, no receipt", async ({ page }) => {
    const title = unique("never mind");
    await signedIn(page);
    await submit(page, `add task: ${title}`);
    await nav(page, "Workflows").click();
    await page.getByRole("link", { name: title }).click();
    await page.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByText(/does not undo/)).toBeVisible();
    await page.getByRole("button", { name: "Confirm cancel" }).click();
    await expect(page.getByRole("region", { name: "Work order" }).getByText("cancelled", { exact: true })).toBeVisible();
    await expect(page.getByRole("region", { name: "Receipt" })).toHaveCount(0);
  });
});
