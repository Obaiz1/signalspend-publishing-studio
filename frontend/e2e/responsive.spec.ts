import { expect, test } from "@playwright/test";
import { expectNoHorizontalOverflow, registerViaApi, uniqueEmail } from "./helpers";

test.skip(({ viewport }) => (viewport?.width ?? 0) < 1200, "this spec sets its own sizes");

const WIDTHS = [320, 390, 768, 1024, 1440];
const PAGES = ["/dashboard", "/projects", "/projects/new", "/media", "/channels", "/publish/new", "/queue", "/calendar", "/settings", "/help"];

test("no horizontal scrolling from 320 px to 1440 px", async ({ page }) => {
  test.setTimeout(240_000);
  await registerViaApi(page, uniqueEmail("responsive"), "Responsive Check");
  for (const w of WIDTHS) {
    await page.setViewportSize({ width: w, height: 900 });
    for (const p of ["/", "/login", ...PAGES]) {
      await page.goto(p);
      await expect.soft(page.getByRole("heading", { level: 1 }), `${p} has a page heading`).toBeVisible();
      await page.waitForLoadState("networkidle");
      await expectNoHorizontalOverflow(page, `${p} @ ${w}px`, true);
    }
  }
});

test("mobile navigation opens and closes after navigating", async ({ page }) => {
  await registerViaApi(page, uniqueEmail("mobilenav"), "Mobile Nav");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/dashboard");
  const toggle = page.getByRole("button", { name: "Open navigation" });
  await expect(toggle).toBeVisible();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("button", { name: "Close navigation" })).toBeVisible();
  await page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Queue" }).click();
  await expect(page).toHaveURL(/\/queue$/);
  await expect(page.getByRole("heading", { level: 1, name: "Publishing queue" })).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});
