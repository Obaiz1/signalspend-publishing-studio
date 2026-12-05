import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { expectAccessible, expectNoHorizontalOverflow, registerViaApi, seedViaApi, shot, uniqueEmail } from "./helpers";

// Axe (WCAG 2.0/2.1/2.2 A + AA) on every main screen, at desktop, tablet and mobile sizes, with real seeded data.
// Serious/critical findings fail the test; minor/moderate counts are recorded as annotations.

const PUBLIC_PAGES = ["/", "/login", "/register"];

test("public pages are accessible", async ({ page }, info) => {
  for (const p of PUBLIC_PAGES) {
    await page.goto(p);
    await page.waitForLoadState("networkidle");
    const n = await expectAccessible(page, p);
    await expectNoHorizontalOverflow(page, p);
    info.annotations.push({ type: "axe", description: `${p}: ${n} minor/moderate finding(s)` });
  }
  if (info.project.name !== "desktop") await shot(page, `${info.project.name}-register`);
});

test("signed-in pages are accessible with real data", async ({ page }, info) => {
  test.setTimeout(240_000);
  const files = {
    png: fs.readFileSync(path.join(__dirname, "../../scripts/.sample-media/front.png")).toString("base64"),
    mp4: fs.readFileSync(path.join(__dirname, "../../scripts/.sample-media/product-demo.mp4")).toString("base64"),
  };
  await registerViaApi(page, uniqueEmail(`a11y-${info.project.name}`), "Accessibility Check");
  const ids = await seedViaApi(page, files);
  const pages: [string, string | RegExp][] = [
    ["/dashboard", /Hello, Accessibility/],
    ["/projects", "Products & projects"],
    [`/projects/${ids.projectId}`, "Seeded Lamp"],
    [`/projects/${ids.projectId}?tab=photos`, "Seeded Lamp"],
    ["/projects/new", "New product project"],
    ["/media", "Media library"],
    [`/videos/${ids.videoId}`, "seed.mp4"],
    ["/channels", "YouTube channels"],
    ["/publish/new", "Schedule a video"],
    ["/queue", "Publishing queue"],
    [`/queue/${ids.scheduleId}`, "Seeded launch video"],
    ["/calendar", "Calendar"],
    ["/settings", "Settings"],
    ["/help", "How publishing works"],
  ];
  for (const [p, heading] of pages) {
    await page.goto(p);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await page.waitForLoadState("networkidle");
    const n = await expectAccessible(page, p);
    await expectNoHorizontalOverflow(page, p);
    info.annotations.push({ type: "axe", description: `${p}: ${n} minor/moderate finding(s)` });
  }
  if (info.project.name !== "desktop") {
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await shot(page, `${info.project.name}-dashboard`);
    await page.goto(`/queue/${ids.scheduleId}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await shot(page, `${info.project.name}-schedule-detail`);
  }
});

test("dark theme keeps contrast", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one size is enough for the theme check");
  await page.emulateMedia({ colorScheme: "dark" });
  await page.addInitScript(() => localStorage.setItem("signalspend.theme", "dark"));
  await page.goto("/");
  await expectAccessible(page, "landing (dark)");
  await registerViaApi(page, uniqueEmail("dark"), "Dark Theme");
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expectAccessible(page, "dashboard (dark)");
  await shot(page, "16-dashboard-dark");
  await page.addInitScript(() => localStorage.setItem("signalspend.theme", "light"));
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expectAccessible(page, "dashboard (light)");
  await shot(page, "17-dashboard-light");
});

test("keyboard: skip link and focus order reach the main content", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "keyboard check on desktop");
  await registerViaApi(page, uniqueEmail("kbd"), "Keyboard User");
  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: /skip to content/i });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#main$/);
  await expect(page.locator("main#main")).toBeFocused();
  // The next Tab lands on the first interactive element inside the main content, with a visible focus ring.
  await page.keyboard.press("Tab");
  const next = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    return { inMain: !!el?.closest("main"), outline: el ? getComputedStyle(el).outlineStyle : "none" };
  });
  expect(next.inMain).toBe(true);
  expect(next.outline).not.toBe("none");
});
