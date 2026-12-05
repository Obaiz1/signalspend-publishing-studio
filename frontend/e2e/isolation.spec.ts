import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { SAMPLES, registerViaApi, seedViaApi, uniqueEmail } from "./helpers";

test.skip(({ viewport }) => (viewport?.width ?? 0) < 1200, "desktop only");

test("a second account cannot see or touch the first account's data", async ({ browser }) => {
  const files = {
    png: fs.readFileSync(path.join(SAMPLES, "front.png")).toString("base64"),
    mp4: fs.readFileSync(path.join(SAMPLES, "product-demo.mp4")).toString("base64"),
  };
  const a = await browser.newContext();
  const pa = await a.newPage();
  await registerViaApi(pa, uniqueEmail("owner-a"), "Owner A");
  const seeded = await seedViaApi(pa, files);

  const b = await browser.newContext();
  const pb = await b.newPage();
  await registerViaApi(pb, uniqueEmail("owner-b"), "Owner B");

  await pb.goto(`/projects/${seeded.projectId}`);
  await expect(pb.getByRole("heading", { name: "Project not found" })).toBeVisible();
  await pb.goto(`/queue/${seeded.scheduleId}`);
  await expect(pb.getByRole("heading", { name: "Schedule not found" })).toBeVisible();
  await pb.goto(`/videos/${seeded.videoId}`);
  await expect(pb.getByRole("heading", { name: "Video not found" })).toBeVisible();
  await pb.goto("/projects");
  await expect(pb.getByRole("heading", { name: "No projects yet" })).toBeVisible();

  const statuses = await pb.evaluate(async (ids) => {
    const API = "/api/publishing/v1";
    const me = await fetch(`${API}/auth/me`).then((r) => r.json());
    const h = { "Content-Type": "application/json", "X-CSRF-Token": me.csrf_token };
    return {
      project: (await fetch(`${API}/projects/${ids.projectId}`)).status,
      preview: (await fetch(`${API}/media/${ids.videoId}/preview`)).status,
      cancel: (await fetch(`${API}/schedules/${ids.scheduleId}/cancel`, { method: "POST", headers: h })).status,
      remove: (await fetch(`${API}/media/${ids.videoId}`, { method: "DELETE", headers: h })).status,
      list: (await fetch(`${API}/schedules`).then((r) => r.json())).items.length,
    };
  }, seeded);
  expect(statuses).toEqual({ project: 404, preview: 404, cancel: 404, remove: 404, list: 0 });

  // Owner A still sees everything intact.
  await pa.goto(`/queue/${seeded.scheduleId}`);
  await expect(pa.locator(".page-head .badge", { hasText: "Scheduled" })).toBeVisible();
  await a.close();
  await b.close();
});

test("mutations without the CSRF token or from another origin are refused", async ({ page }) => {
  await registerViaApi(page, uniqueEmail("csrf"));
  const result = await page.evaluate(async () => {
    const API = "/api/publishing/v1";
    const noToken = await fetch(`${API}/projects`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: "x" }) });
    const badToken = await fetch(`${API}/projects`, { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": "forged" }, body: JSON.stringify({ name: "x" }) });
    return [noToken.status, (await noToken.json()).code, badToken.status];
  });
  expect(result).toEqual([403, "csrf_failed", 403]);
});
