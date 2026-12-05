import { expect, test, type Page } from "@playwright/test";
import path from "node:path";
import { PASSWORD, SAMPLES, expectAccessible, shot, uniqueEmail } from "./helpers";

test.skip(({ viewport }) => (viewport?.width ?? 0) < 1200, "full journey runs on desktop only");

const ANGLES: [string, string][] = [
  ["front", "front.png"],
  ["back", "back.png"],
  ["left", "left.png"],
  ["right", "right.png"],
  ["top", "top.png"],
  ["detail", "detail.png"],
  ["in-use", "in-use.jpg"],
];

function karachi(offsetMs: number) {
  const d = new Date(Date.now() + offsetMs);
  const date = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Karachi", year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
  const time = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Karachi", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(d);
  return { date, time };
}

async function answerDetails(page: Page) {
  await page.getByRole("group", { name: /made for kids/i }).getByRole("radio", { name: /^\s*No\b/ }).check();
  await page.getByRole("group", { name: /altered or synthetic/i }).getByRole("radio", { name: /^\s*Yes\b/ }).check();
}

test("product → photos → MP4 → channel → schedule → worker publishes with the browser closed", async ({ page, context }) => {
  test.setTimeout(10 * 60_000);
  const email = uniqueEmail("journey");

  // Landing and registration
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("browser closed");
  await shot(page, "01-landing");
  await page.goto("/register");
  await page.getByLabel("Display name").fill("Ayesha Khan");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/dashboard/);
  await expect(page.getByRole("heading", { name: "Hello, Ayesha" })).toBeVisible();
  await expect(page.getByText("Get started")).toBeVisible();
  await shot(page, "02-dashboard-new-account");

  // Project wizard: details
  await page.goto("/projects/new");
  await page.getByLabel("Product name").fill("Aurora Desk Lamp");
  await page.getByLabel("Brand").fill("Lumen");
  await page.getByLabel("Category").fill("Home office");
  await page.getByLabel("Price (as shown to buyers)").fill("PKR 7,999");
  await page.getByLabel("Description").fill("A warm, dimmable desk lamp with three colour temperatures and USB-C power.");
  await page.getByLabel("Key features").fill("Three colour temperatures\nUSB-C powered\nTouch dimmer");
  await page.getByLabel("Target audience").fill("Students and home-office workers");
  await page.getByLabel("Keywords").fill("desk lamp, home office, led");
  await shot(page, "03-project-details");
  await page.getByRole("button", { name: "Save and add photos" }).click();
  await expect(page).toHaveURL(/step=2/);
  const projectId = new URL(page.url()).searchParams.get("id")!;

  // Multi-angle photos (verified synchronously on the server)
  for (const [angle, file] of ANGLES) {
    await page.getByLabel("Angle for the next upload").selectOption(angle);
    const before = await page.locator(".media-grid .media-card").count();
    await page.locator('input[type="file"]').setInputFiles(path.join(SAMPLES, file));
    await expect(page.locator(".media-grid .media-card")).toHaveCount(before + 1);
  }
  await expect(page.getByText("all main angles covered")).toBeVisible();
  await expect(page.locator(".media-grid img")).toHaveCount(ANGLES.length);
  await shot(page, "04-project-photos");
  await page.getByRole("button", { name: "Continue" }).click();

  // External brief + finished MP4 (verified by the worker)
  await page.getByRole("button", { name: "Generate the brief" }).click();
  await expect(page.getByLabel("External video brief")).toHaveValue(/Aurora Desk Lamp/);
  await expect(page.getByLabel("External video brief")).toHaveValue(/Reference images \(7\)[\s\S]*7\. in use \(in-use\.jpg\)/);
  await page.locator('input[type="file"][accept="video/mp4"]').setInputFiles(path.join(SAMPLES, "product-demo.mp4"));
  await expect(page.locator("article .badge.ok", { hasText: "Verified" })).toBeVisible({ timeout: 60_000 });
  const player = page.locator("video.player");
  await expect(player).toBeVisible();
  await expect.poll(() => player.evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 30_000 }).toBeGreaterThanOrEqual(2);
  await expect(page.getByText("1280×720")).toBeVisible();
  await expect(page.getByText("avc1 + mp4a")).toBeVisible();
  await shot(page, "05-brief-and-video");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("is ready")).toBeVisible();
  const scheduleHref = await page.getByRole("link", { name: "Schedule this video" }).getAttribute("href");
  const videoId = new URLSearchParams(scheduleHref!.split("?")[1]).get("video")!;

  // Connect the simulated channel through the (local) consent screen
  await page.goto("/channels");
  await page.getByRole("button", { name: "Connect a channel" }).click();
  await expect(page).toHaveURL(/\/channels\/demo-consent/);
  await expect(page.getByText("SIMULATED consent screen")).toBeVisible();
  await shot(page, "06-demo-consent");
  await page.getByRole("button", { name: "Allow" }).click();
  await expect(page).toHaveURL(/result=connected/);
  await expect(page.getByText("Channel connected. Nothing has been published")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Demo Product Lab/ })).toBeVisible();
  await shot(page, "07-channels");

  // Schedule #1: private upload ~3 minutes from now
  const soon = karachi(3 * 60_000);
  await page.goto(`/publish/new?project=${projectId}&video=${videoId}`);
  await expect(page.getByRole("radio", { name: /product-demo\.mp4/ })).toBeChecked();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByLabel("Channel", { exact: true })).not.toHaveValue("");
  await page.getByLabel("Date", { exact: true }).fill(soon.date);
  await page.getByLabel("Time", { exact: true }).fill(soon.time);
  await expect(page.getByText(/Upload starts:/)).toBeVisible();
  await shot(page, "08-schedule-channel-time");
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByLabel("Title", { exact: true })).toHaveValue("Aurora Desk Lamp");
  await page.getByLabel("Title", { exact: true }).fill("Aurora Desk Lamp — 30-second tour");
  await answerDetails(page);
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("checkbox", { name: /I own or have permission/ }).check();
  await expectAccessible(page, "schedule review");
  await shot(page, "09-schedule-review");
  await page.getByRole("button", { name: "Schedule upload" }).click();
  await expect(page).toHaveURL(/\/queue\/[0-9a-f-]+\?created=1/);
  const firstId = page.url().split("/queue/")[1].split("?")[0];
  await expect(page.locator(".page-head .badge", { hasText: "Scheduled" })).toBeVisible();
  await shot(page, "10-schedule-created");

  // Schedule #2: public, native release in two days — needs repeat confirmation, then cancel it
  const later = karachi(2 * 86_400_000);
  await page.goto(`/publish/new?project=${projectId}&video=${videoId}`);
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("radio", { name: /^\s*Public/ }).check();
  await page.getByRole("radio", { name: /YouTube releases at the time/ }).check();
  await page.getByLabel("Date", { exact: true }).fill(later.date);
  await page.getByLabel("Time", { exact: true }).fill("18:00");
  await expect(page.getByText(/Goes public:/)).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByLabel("Title", { exact: true }).fill("Aurora Desk Lamp — launch day");
  await answerDetails(page);
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("checkbox", { name: /I own or have permission/ }).check();
  await page.getByRole("checkbox", { name: /become public/ }).check();
  await page.getByRole("button", { name: "Schedule upload" }).click();
  await expect(page.getByText("This video is already scheduled to this channel")).toBeVisible();
  await page.getByRole("checkbox", { name: /upload it again as a separate video/ }).check();
  await page.getByRole("button", { name: "Schedule upload" }).click();
  await expect(page).toHaveURL(/\/queue\/[0-9a-f-]+\?created=1/);
  await expect(page.getByText("Upload starts")).toBeVisible();
  await page.goto("/calendar");
  await expect(page.locator(".cal-item")).toHaveCount(2);
  await shot(page, "11-calendar");
  await page.goBack();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Cancel this schedule?" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel schedule" }).click();
  await expect(page.locator(".page-head .badge", { hasText: "Cancelled" })).toBeVisible();

  await page.goto("/queue");
  await expect(page.locator("table.data tbody tr")).toHaveCount(2);
  await shot(page, "12-queue");

  // Close every page: from here on only the worker and the database are involved.
  const runAt = Date.now();
  await page.close();
  let state = "";
  for (let i = 0; i < 120; i++) {
    const r = await context.request.get(`/api/publishing/v1/schedules/${firstId}`);
    state = (await r.json()).state;
    if (state === "completed" || state === "failed" || state === "needs_review") break;
    await new Promise((res) => setTimeout(res, 3000));
  }
  expect(state, "worker finished the upload while no page was open").toBe("completed");
  test.info().annotations.push({ type: "worker", description: `completed ${Math.round((Date.now() - runAt) / 1000)} s after the browser page closed` });

  const again = await context.newPage();
  await again.goto(`/queue/${firstId}`);
  await expect(again.locator(".page-head .badge", { hasText: "Uploaded privately" })).toBeVisible();
  await expect(again.getByText(/^SIM-[0-9A-F]{10}$/)).toBeVisible();
  await expect(again.locator('a[href*="youtube.com"]')).toHaveCount(0);
  await expect(again.getByText("Finished and verified")).toBeVisible();
  await expect(again.getByText("Upload finished (video is private on YouTube)")).toBeVisible();
  await shot(again, "13-schedule-completed");

  await again.goto("/dashboard");
  await expect(again.locator(".kpi", { hasText: "Successful" }).locator(".kpi-value")).toHaveText("1");
  await expect(again.locator(".kpi", { hasText: "Success rate" })).toContainText("1 of 1 finished");
  await shot(again, "14-dashboard-after-publish");
  await again.goto("/media");
  await expect(again.locator(".media-grid .media-card")).toHaveCount(ANGLES.length + 1);
  await shot(again, "15-media-library");
});
