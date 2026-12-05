# UI journeys

Each journey lists the pages, what the user sees and how it is tested. Screenshots are from the automated
browser run in demo mode (`frontend/e2e/journey.spec.ts`, Microsoft Edge, 1440×900, time zone Asia/Karachi) with
synthetic data only.

## Page map

| Route | Purpose |
|---|---|
| `/` | Landing: what the studio does, demo-mode notice, sign in / create account |
| `/register`, `/login` | Account; `?next=` returns to the page that asked for sign-in (same-origin paths only) |
| `/dashboard` | Counts by status, success rate with its denominator, next 7 days, upcoming, recent results, channels, storage, worker status, "Get started" checklist for new accounts |
| `/projects`, `/projects/new`, `/projects/{id}` | Product projects: 3-step wizard (details → photos → video), project page with photos, videos, thumbnails, brief and schedules |
| `/media` | Library of every photo, video and thumbnail across projects, with usage |
| `/videos/{id}` | One video: player, verified facts, where it is scheduled |
| `/publish/new` | Schedule wizard: video → channel & time → details → review |
| `/calendar` | Month view of schedules in the user's time zone |
| `/queue`, `/queue/{id}` | Filterable list (scheduled, pending, success, failed, cancelled, drafts) and detail with timeline, worker attempts and actions |
| `/channels`, `/channels/demo-consent` | Connect, verify, reconnect, disconnect (with impact); simulated consent page in demo mode |
| `/settings` | Profile, time zone, password, delete account |
| `/help` | What every status means, demo vs live, limits |

## J1 — First run: account to first scheduled upload (tested end to end)

| Step | User action | What they see | Screenshot |
|---|---|---|---|
| 1 | Opens the landing page | Promise "…with the browser closed", demo notice | `01-landing.png` |
| 2 | Creates an account | Dashboard "Hello, …" with a Get-started checklist | `02-dashboard-new-account.png` |
| 3 | New project: product details | Form with name, brand, category, price, description, features, audience, keywords | `03-project-details.png` |
| 4 | Uploads 7 photos, one per angle | Each photo verified on upload; "all main angles covered" | `04-project-photos.png` |
| 5 | Generates the brief, makes the video elsewhere, uploads the MP4 | Copyable brief listing the 7 reference images; video verified by the worker (1280×720, avc1 + mp4a) and playable | `05-brief-and-video.png` |
| 6 | Connects a channel | SIMULATED consent screen → "Channel connected. Nothing has been published" | `06-demo-consent.png`, `07-channels.png` |
| 7 | Schedules a private upload 3 minutes ahead | Wizard shows "Upload starts: …" in local time | `08-schedule-channel-time.png` |
| 8 | Fills title, description, tags, category, made-for-kids, synthetic disclosure, confirms rights | Review page (axe-checked) | `09-schedule-review.png` |
| 9 | Clicks "Schedule upload" | Detail page with status "Scheduled" | `10-schedule-created.png` |

## J2 — Public release, repeat warning and cancel (tested)

A second schedule of the same video to the same channel, public, using YouTube's own release time two days later.
The wizard asks for the extra public confirmation; the API answers that the video is already scheduled to this
channel, and the user ticks "upload it again as a separate video". The calendar shows both schedules
(`11-calendar.png`). The user cancels the second one from its detail page through a confirmation dialog; the
queue lists both, one cancelled (`12-queue.png`).

## J3 — The worker publishes with the browser closed (tested)

The test closes the page. Only the API, worker and database remain. The worker claims the job at the upload time,
uploads, waits for processing and reads the result back. A new page then shows "Uploaded privately", a `SIM-` ID,
no youtube.com link and the timeline "Finished and verified" (`13-schedule-completed.png`). The dashboard counts
1 successful, "1 of 1 finished" (`14-dashboard-after-publish.png`), and the media library lists 7 photos and
the video (`15-media-library.png`). Last full run: completed 171 s after the page closed.

## J4 — Two users cannot see each other's data (tested)

`e2e/isolation.spec.ts`: a second account opening the first account's project, schedule, video preview, cancel and
delete URLs gets "not found" (API 404), and its lists are empty. A mutation without the CSRF token, or from another
origin, is refused.

## J5 — Small screens, themes and keyboard (tested)

- Tablet (768×1024) and mobile (390×844): every public and signed-in page passes axe; the menu button opens an
  off-canvas navigation that closes after choosing a page (`tablet-*.png`, `mobile-*.png`).
- No horizontal scrolling at 320, 390, 768, 1024 and 1440 px.
- Dark and light themes both pass contrast checks (`16-dashboard-dark.png`, `17-dashboard-light.png`).
- Keyboard: the first Tab focuses "Skip to content", Enter moves focus into the main content.

## J6 — When something goes wrong (backend-tested; shown in the UI by the same status labels)

Labels are produced by `schedules/state.py::display` and the review reasons in `REVIEW_REASONS`; the browser shows
them as returned.

| Situation | Status label and explanation shown | Action offered |
|---|---|---|
| Network drop during upload | Timeline event "Upload resumed from the confirmed offset" | None needed |
| Transient YouTube error | "Retrying soon" | Wait, or cancel |
| Daily upload quota used up | "Retrying soon" with "YouTube upload quota is exhausted; waiting for the daily reset." | Wait, or cancel |
| Final upload response lost, session gone | "Needs your review": "…It may or may not exist on YouTube. Check YouTube Studio, then link the video ID or approve a new upload." | Link a video ID, or confirm a new upload |
| Google access revoked or expired | "Needs reconnect"; the channel shows a reconnect button | Reconnect the same channel; queued work resumes |
| Public schedule missed by more than the grace time (worker was down) | "Needs your review": "…the public release was held instead of publishing late." | Reschedule or publish now |
| Thumbnail refused by YouTube | "Needs your review": "The custom thumbnail was refused…" | Accept the default thumbnail or replace it |
| Real uploads switched off on a live server | "Needs your review": "…Nothing was sent…" | Operator enables uploads, then retry |
| Worker not running | Dashboard pill "Worker not responding" | Start the worker; jobs wait in the queue |

## J7 — Live mode differences (implemented, not live-verified)

Consent goes to Google instead of the simulated page; the completed schedule shows a real watch link only in
live mode; the SIMULATED banner is absent. See DEPLOYMENT.md and LIMITATIONS.md.
