import { request } from "@playwright/test";
import { expect, runRegion, signIn, signedIn, stack, startRun, test } from "./fixtures";

test.describe("signing in", () => {
  test("a wrong token is refused and the right one is accepted", async ({ page }) => {
    await signIn(page, "definitely-not-the-owner-token");
    await expect(page.getByRole("alert")).toHaveText("That token was not accepted.");
    await expect(page.getByLabel("Owner token")).toHaveValue(""); // the token never lingers in the field
    await expect(page.getByRole("heading", { name: "Overview" })).toHaveCount(0);

    await signIn(page);
    await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  });

  test("the owner token is never kept in page storage", async ({ page }) => {
    await signedIn(page);
    const stored = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
    expect(stored).not.toContain(stack.token());
    const cookies = await page.context().cookies();
    const session = cookies.find((c) => c.name === "sivart_session");
    expect(session?.httpOnly).toBe(true);
    expect(session?.sameSite).toBe("Strict");
    expect(session?.value).not.toContain(stack.token());
  });
});

test.describe("running a skill", () => {
  test("project status runs end to end and the report is readable", async ({ page }) => {
    await signedIn(page);
    await startRun(page, stack.repo());

    await expect(runRegion(page).getByText("succeeded", { exact: true })).toBeVisible();
    const activity = page.getByRole("complementary", { name: "Run activity" });
    await expect(activity.getByText("Status: queued")).toBeVisible();
    await expect(activity.getByText("Status: succeeded")).toBeVisible();
    await expect(activity.getByText(/Saved report\.md \(sha256 [0-9a-f]{10}…\)/)).toBeVisible();

    await page.getByRole("listitem").filter({ hasText: "report.md" }).getByRole("button", { name: "View" }).click();
    const report = page.locator("pre").first();
    await expect(report).toContainText("# Project status");
    await expect(report).toContainText("`main`");
    await expect(report).toContainText("`first commit`");
    await expect(report).toContainText("TODO write the real docs"); // repo text, shown as plain text
  });

  test("a folder outside the approved roots fails clearly and echoes nothing", async ({ page }) => {
    await signedIn(page);
    await startRun(page, stack.outside());

    await expect(runRegion(page).getByText("failed", { exact: true })).toBeVisible();
    const activity = page.getByRole("complementary", { name: "Run activity" });
    await expect(activity.getByText(/not inside an approved root/)).toBeVisible();
    await expect(page.getByText("This run saved no files.")).toBeVisible();
    // The run card shows the folder the owner typed, which is their own input. What must never
    // carry the path is the failure itself: the reason text, the activity feed, the error notice.
    const failure = runRegion(page).getByRole("alert");
    await expect(failure).toContainText("Failed: PathDeniedError");
    await expect(failure).not.toContainText(stack.outside());
    await expect(activity).not.toContainText(stack.outside());
  });

  test("the runs list shows earlier runs with their final status", async ({ page }) => {
    await signedIn(page);
    await page.getByRole("link", { name: "Runs" }).click();
    const list = page.getByRole("list", { name: "Recent runs" });
    // "At least one", not an exact count: a retried test legitimately adds more runs.
    await expect(list.getByText("succeeded", { exact: true }).first()).toBeVisible();
    await expect(list.getByText("failed", { exact: true }).first()).toBeVisible();
  });
});

test.describe("the worker", () => {
  test("the top bar says a worker is running, and the status shows it", async ({ page }) => {
    // The throwaway stack starts a worker, so the chip must read running (the case where it reads
    // "not running" is proved against real Postgres in the Python integration tests).
    await signedIn(page);
    await expect(page.getByText("Worker: running")).toBeVisible();
    await expect(page.getByText("Worker: not running")).toHaveCount(0);

    const status = await page.request.get(`${stack.baseUrl()}/status`, {
      headers: { Authorization: `Bearer ${stack.token()}` },
    });
    expect((await status.json()).worker).toBe("running");
  });
});

test.describe("controls", () => {
  test("emergency stop needs a second click and reports what it did", async ({ page }) => {
    await signedIn(page);
    await page.getByRole("button", { name: "Emergency stop" }).click();
    await expect(page.getByRole("button", { name: "Confirm: stop all runs" })).toBeVisible();
    await page.getByRole("button", { name: "Confirm: stop all runs" }).click();
    await expect(page.getByText("Stopped 0 runs")).toBeVisible();
  });

  test("the command palette jumps to a page from the keyboard", async ({ page }) => {
    await signedIn(page);
    await page.keyboard.press("Control+k");
    const palette = page.getByRole("dialog", { name: "Command palette" });
    await expect(palette).toBeVisible();
    await palette.getByLabel("Command").fill("runs");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/#\/runs$/);
    // `exact`: Overview has headings like "Active runs", and the page may still be Overview for a
    // moment after the URL changes; a substring match then throws instead of waiting.
    await expect(page.getByRole("heading", { name: "Runs", exact: true })).toBeVisible();
  });

  test("unbuilt modules sit under Planned and cannot be opened", async ({ page }) => {
    await signedIn(page);
    const nav = page.getByRole("navigation", { name: "Primary" });
    for (const name of ["Projects", "Automations", "Memory", "Research", "Content", "Settings"]) {
      await expect(nav.getByRole("link", { name })).toHaveCount(0);
    }
    await expect(nav.getByText("Planned")).toBeVisible();
    await expect(nav.getByText("Deferred")).toHaveCount(0);
  });

  test("the theme choice survives a reload", async ({ page }) => {
    await signedIn(page);
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.getByRole("button", { name: "Switch to light theme" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  });
});

test.describe("security", () => {
  test("signing out ends a copied session cookie too", async ({ page }) => {
    await signedIn(page);
    const copied = (await page.context().cookies()).find((c) => c.name === "sivart_session");
    expect(copied).toBeDefined();
    const cookie = `sivart_session=${copied?.value ?? ""}`;

    const before = await request.newContext({ baseURL: stack.baseUrl(), extraHTTPHeaders: { Cookie: cookie } });
    expect((await before.get("/runs")).status()).toBe(200);
    await before.dispose();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByLabel("Owner token")).toBeVisible();

    const after = await request.newContext({ baseURL: stack.baseUrl(), extraHTTPHeaders: { Cookie: cookie } });
    expect((await after.get("/runs")).status()).toBe(401);
    await after.dispose();
  });

  test("the page is served with a strict content security policy", async ({ page }) => {
    const response = await page.goto("/");
    const headers = response?.headers() ?? {};
    expect(headers["content-security-policy"]).toContain("script-src 'self'");
    expect(headers["content-security-policy"]).toContain("frame-ancestors 'none'");
    expect(headers["x-content-type-options"]).toBe("nosniff");
  });
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 375, height: 800 } });

  test("the sidebar starts icon-only and the page does not scroll sideways", async ({ page }) => {
    await signedIn(page);
    await page.getByRole("link", { name: "Skills" }).waitFor();
    const sidewaysOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(sidewaysOverflow).toBeLessThanOrEqual(0);
    // Icon-only: the sidebar is narrow, yet each link keeps its accessible name for screen readers.
    const sidebar = await page.getByRole("navigation", { name: "Primary" }).boundingBox();
    expect(sidebar?.width ?? 999).toBeLessThan(80);
    await expect(page.getByRole("link", { name: "Skills" })).toBeVisible();
  });
});
