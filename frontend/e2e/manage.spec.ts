import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { registerViaApi, seedViaApi, uniqueEmail } from "./helpers";

// R09: edit, reschedule and remove a scheduled upload through the UI, checking the API agrees after each step.
test.skip(({ viewport }) => (viewport?.width ?? 0) < 1200, "desktop only");

const API = "/api/publishing/v1";

function karachiDate(offsetDays: number): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Karachi", year: "numeric", month: "2-digit", day: "2-digit" })
    .format(new Date(Date.now() + offsetDays * 86_400_000));
}

test("edit, reschedule and remove a scheduled upload", async ({ page }) => {
  test.setTimeout(180_000);
  const files = {
    png: fs.readFileSync(path.join(__dirname, "../../scripts/.sample-media/front.png")).toString("base64"),
    mp4: fs.readFileSync(path.join(__dirname, "../../scripts/.sample-media/product-demo.mp4")).toString("base64"),
  };
  await registerViaApi(page, uniqueEmail("manage"), "Queue Manager");
  const { scheduleId } = await seedViaApi(page, files);
  const get = async () => (await page.request.get(`${API}/schedules/${scheduleId}`)).json();
  const before = await get();
  expect(before.state).toBe("scheduled");

  // Edit the title and move the upload two days later, keeping 18:00 local time.
  await page.goto(`/queue/${scheduleId}`);
  await expect(page.getByRole("heading", { level: 1, name: "Seeded launch video" })).toBeVisible();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Edit schedule" });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Title", { exact: true }).fill("Seeded launch video — moved");
  const newDate = karachiDate(5);
  await dialog.getByLabel("Date", { exact: true }).fill(newDate);
  await dialog.getByRole("button", { name: "Save changes" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Saved.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Seeded launch video — moved" })).toBeVisible();

  const after = await get();
  expect(after.title).toBe("Seeded launch video — moved");
  expect(after.local_time).toBe(`${newDate}T18:00`);
  expect(after.version).toBeGreaterThan(before.version);
  expect(after.state).toBe("scheduled");
  expect(new Date(after.scheduled_at_utc).getTime() - new Date(before.scheduled_at_utc).getTime()).toBe(2 * 86_400_000);

  // The calendar shows it on the new day only.
  await page.goto("/calendar");
  await expect(page.locator(".cal-item", { hasText: "moved" })).toHaveCount(1);

  // Remove it: never uploaded, so the dialog says nothing was uploaded; it leaves the queue and the API answers 404.
  await page.goto(`/queue/${scheduleId}`);
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  const confirm = page.getByRole("dialog", { name: "Remove from the queue?" });
  await expect(confirm).toContainText("Nothing was uploaded.");
  await confirm.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page).toHaveURL(/\/queue$/);
  await expect(page.getByText("Seeded launch video — moved")).toHaveCount(0);
  expect((await page.request.get(`${API}/schedules/${scheduleId}`)).status()).toBe(404);
});
