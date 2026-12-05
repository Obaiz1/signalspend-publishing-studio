import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import path from "node:path";

export const SAMPLES = path.resolve(__dirname, "../../scripts/.sample-media");
export const SHOTS = path.resolve(__dirname, "../../docs/screenshots");
export const PASSWORD = "e2e-Correct-Horse-42";

export function uniqueEmail(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}@example.com`;
}

export async function shot(page: Page, name: string) {
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true });
}

/** Fail on any serious/critical WCAG 2.x A/AA violation on the current page. */
export async function expectAccessible(page: Page, label: string) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  const summary = bad.map((v) => `${v.id} (${v.impact}): ${v.nodes.length} node(s) — ${v.nodes.map((n) => `${n.target.join(" ")} [${n.any[0]?.message ?? n.failureSummary ?? ""}]`).slice(0, 4).join(" | ")}`);
  expect(summary, `${label}: accessibility violations`).toEqual([]);
  return results.violations.length;
}

export async function expectNoHorizontalOverflow(page: Page, label: string, soft = false) {
  const { overflow, culprit } = await page.evaluate(() => {
    const root = document.documentElement;
    const limit = root.clientWidth;
    let culprit = "";
    for (const el of Array.from(document.querySelectorAll<HTMLElement>("main *"))) {
      const r = el.getBoundingClientRect();
      if (r.right > limit + 1 && r.width > 0) {
        culprit = `${el.tagName.toLowerCase()}${el.className && typeof el.className === "string" ? "." + el.className.trim().split(/\s+/).join(".") : ""} (right=${Math.round(r.right)})`;
        break;
      }
    }
    return { overflow: root.scrollWidth - limit, culprit };
  });
  (soft ? expect.soft : expect)(overflow, `${label}: horizontal overflow in px ${culprit}`).toBeLessThanOrEqual(1);
}

/** Register through the API from inside the page so the browser holds the session cookie. */
export async function registerViaApi(page: Page, email: string, name = "E2E Tester") {
  await page.goto("/");
  const status = await page.evaluate(
    async ({ email, name, password }) => {
      const c = await fetch("/api/publishing/v1/auth/csrf").then((r) => r.json());
      const r = await fetch("/api/publishing/v1/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": c.csrf_token },
        body: JSON.stringify({ email, password, display_name: name, timezone: "Asia/Karachi" }),
      });
      return r.status;
    },
    { email, name, password: PASSWORD },
  );
  expect(status).toBe(201);
}

/** Create a project with one photo, a verified video and a simulated channel, entirely through the public API. */
export async function seedViaApi(page: Page, files: { png: string; mp4: string }) {
  return page.evaluate(async ({ png, mp4 }) => {
    const API = "/api/publishing/v1";
    const me = await fetch(`${API}/auth/me`).then((r) => r.json());
    const h = { "Content-Type": "application/json", "X-CSRF-Token": me.csrf_token };
    const post = (p: string, body?: unknown) => fetch(`${API}${p}`, { method: "POST", headers: h, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
    const project = await post("/projects", { name: "Seeded Lamp", brand: "Lumen", category: "Home", description: "Seeded for accessibility checks.", keywords: ["lamp"] });
    async function upload(kind: string, b64: string, mime: string, angle: string | null) {
      const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
      const init = await post("/media/uploads/init", { project_id: project.id, kind, filename: `seed.${mime.split("/")[1]}`, mime, size: bin.length, angle });
      await fetch(init.upload.url, { method: "PUT", headers: init.upload.headers, body: bin });
      return post(`/media/uploads/${init.asset.id}/complete`);
    }
    await upload("image", png, "image/png", "front");
    const video = await upload("video", mp4, "video/mp4", null);
    for (let i = 0; i < 40; i++) {
      const v = await fetch(`${API}/media/${video.id}`).then((r) => r.json());
      if (v.asset.state === "ready") break;
      await new Promise((r) => setTimeout(r, 500));
    }
    const connect = await post("/channels/youtube/connect");
    const state = new URL(connect.authorization_url).searchParams.get("state");
    await fetch(`${API}/channels/youtube/callback?state=${state}&code=sim-code.product-lab.seed`, { redirect: "manual" });
    const channels = await fetch(`${API}/channels`).then((r) => r.json());
    const when = new Date(Date.now() + 3 * 86_400_000);
    const local = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Karachi", year: "numeric", month: "2-digit", day: "2-digit" }).format(when);
    const sched = await fetch(`${API}/schedules`, {
      method: "POST",
      headers: { ...h, "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({
        project_id: project.id, video_id: video.id, connection_id: channels.items[0].id, title: "Seeded launch video",
        description: "Seeded", tags: ["lamp"], category_id: "26", made_for_kids: false, contains_synthetic_media: false,
        target_visibility: "private", local_time: `${local}T18:00`, timezone: "Asia/Karachi", approve: true, confirm_rights: true,
      }),
    }).then((r) => r.json());
    return { projectId: project.id as string, videoId: video.id as string, scheduleId: sched.id as string };
  }, files);
}
