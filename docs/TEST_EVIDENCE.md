# Test evidence

All results below were produced on 2026-12-05 on the development machine (Windows 11; Python 3.12.15 in
`backend/.venv`; Node 24.14; PostgreSQL 17 in Docker on 127.0.0.1:5434; Microsoft Edge for browser tests).
Nothing here was run against Google, YouTube or Cloudflare: live checks are **BLOCKED — live integration not
verified** (last section).

## Summary

| Suite | Command | Result |
|---|---|---|
| Backend tests (real PostgreSQL) | `cd backend && .venv/Scripts/python -m pytest -q` | **143 passed**, 0 failed (133 s); 1 warning (Starlette deprecation of httpx in its TestClient) |
| Backend lint | `.venv/Scripts/python -m ruff check .` | All checks passed |
| Scripts lint | `ruff check scripts --line-length 120 --select E,F,I,B,UP` | All checks passed |
| Frontend types + lint | `cd frontend && npm run check` | Pass (tsc + eslint, exit 0) |
| Frontend production build | `npm run build` | Pass (exit 0), 18 routes |
| Browser tests (Playwright + axe) | `npx playwright test` (demo stack running) | **14 passed, 4 skipped (by design), 0 failed** — 18 tests, 7.1 min |
| Smoke script | `python scripts/smoke.py` | 13/13 PASS |
| Seed script | `python scripts/seed_demo.py --email …` | Creates the project, 7 photos, thumbnail, verified video, channel and 4 schedules |
| Docker | `docker compose config -q`; image builds (from a copy outside OneDrive) | Config valid. Frontend image **built**, started and served `/` (200) with CSP and security headers as user `node`. Backend image **built** (second attempt; the first stopped on a PyPI read timeout inside Docker, then pip got a longer timeout and retries): liveness 200, readiness 503 without a database (as intended), user `studio`, Alembic head `0001`, 442 MB. A full `docker compose up` stack was **not** run, because the development stack was using the same ports |
| Secret and privacy scan | `grep` over every file to be committed for private keys, cloud/Google/GitHub token patterns, Fernet-like keys, personal emails and local user paths; dry-run of `git add` checked for `.env`, `.data/`, media, logs, dumps, build output | No findings; ignored runtime files are not staged |
| Existing app unchanged | `git diff --stat 9c5f415 -- . ':!project4'` and `git status --porcelain -- . ':!project4'` | Both empty |

## Backend tests by file

| File | Tests | What they cover |
|---|---|---|
| `test_auth.py` | 14 | Register/login/logout, Argon2id, cookie flags, CSRF + Origin, session expiry, rate limit, disabled accounts, profile/password, two-user isolation, account deletion |
| `test_config.py` | 11 | Live mode fails closed for each missing/unsafe setting; demo refuses real uploads; demo keys shared atomically |
| `test_oauth.py` | 13 | Connect, denied consent, state replay/expiry/garbage, session binding, partial scopes, missing refresh token, reconnect to the same channel only, refresh rotation, concurrent refresh, transient vs `invalid_grant`, disconnect impact, state pruning |
| `test_google_adapter.py` | 18 | Against a fake Google server: auth URL (PKCE, offline, exact scope), always-private insert with synthetic disclosure, resumable 308 chunks, lost response recovered by status query, publishAt rules, token exchange/refresh, error classification, log redaction |
| `test_media.py` | 18 | Angles, MIME spoofing, corrupt files, video facts, QuickTime refused, size mismatch, signed URL expiry, idempotent complete, abandoned intents, cross-user access, quotas (incl. concurrent reservations), referenced assets, project CRUD, path traversal, CORS, Range preview |
| `test_r2_storage.py` | 7 | R2 adapter offline (botocore Stubber): presigned PUT/GET shape and expiry, unsafe keys, 404/403 mapping without leaking provider text, ranged and size-limited reads, copy and idempotent delete |
| `test_schedules.py` | 11 | Karachi/DST conversion, validation, cross-tenant refs, idempotency + repeat confirmation, draft/approve, edit/reschedule with versions, cancel/delete, derived dashboard counts, exhaustive transition table, never "Published" without public readback |
| `test_worker.py` | 29 | Upload with the browser closed, public/unlisted, native release across a worker restart, two workers, crash mid-upload resume, network drop (multi-chunk and single-chunk), lost/ambiguous final response, retries, quota wait, permanent/processing failures, thumbnail refusal, revoked auth, late jobs, cancel/edit races, disconnect rules, heartbeat, real uploads disabled, processing timeout, account deletion |
| `test_api_extras.py` | 5 | Meta lists, media detail, group filter before limit, disconnect impact with in-flight work, configurable registration limit |
| `test_serverless.py` | 17 | Hosted-demo mode: database storage (round trip, ranges, copy, limits, key validation), part layout and ranges across part boundaries, uploads in parts over HTTP (retried part, open-ended range capped at one part, 416 `range_required`, publish through a tick), malformed parts refused, image and video uploads with inline verification, oversize PUT refused, tick endpoint auth (401/404, hidden from OpenAPI), one tick carrying a due upload to completion, tick budget, rate limits shared by two API instances (hashed keys, sliding window, pruning), `x-real-ip`, config rules, migration `0003` splitting a 9 MB blob and its downgrade restoring it |
| **Total** | **143** | |

The browser checks also passed `P4_REGISTER_PER_HOUR=500` to the API, because every test registers from the same IP.

## Browser tests (Playwright 1.62, Microsoft Edge)

Projects: desktop 1440×900 (all specs), tablet 768×1024 and mobile 390×844 (`a11y.spec.ts` only). Axe rules:
WCAG 2.0/2.1/2.2 A and AA; serious or critical findings fail the test.

| Spec | Tests | Checks |
|---|---|---|
| `journey.spec.ts` | 1 (desktop) | Register → product → 7 angle photos → brief → MP4 verified and playing → simulated consent → two schedules (one public with repeat confirmation, then cancelled) → calendar → queue → **page closed** → worker completes → "Uploaded privately", `SIM-` ID, no youtube.com link → dashboard 1 of 1 → media library. Screenshots 01–15 |
| `manage.spec.ts` | 1 (desktop) | Edit title and reschedule +2 days through the UI (API shows new local time, +48 h UTC, higher version), calendar shows it once, remove → "Nothing was uploaded." → API 404 |
| `isolation.spec.ts` | 2 (desktop) | Second account: project, schedule, preview, cancel, delete, lists all denied (404/empty); mutation without CSRF token or from another origin refused |
| `responsive.spec.ts` | 2 (desktop) | No horizontal overflow at 320/390/768/1024/1440 px on every page; mobile navigation opens, navigates, closes |
| `a11y.spec.ts` | 4 × 3 sizes | Public pages; 14 signed-in pages with seeded data; dark and light contrast (desktop); keyboard skip link (desktop) |

Skipped by design: the dark/light and keyboard tests on tablet and mobile (4).

Final run (production build of the frontend, `next start`): **14 passed, 4 skipped, 0 failed in 7.1 minutes.**
In that run the journey's page closed at 21:23:25 (Asia/Karachi); the schedule was due at 21:26; the worker
started and finished the upload at 21:26:01 (small sample file), saw processing finish at 21:26:38 and marked it
"Finished and verified" (`13-schedule-completed.png`, `SIM-F569E7A44A`). All 23 screenshots in
`docs/screenshots/` come from this run.

**OneDrive note.** In this working copy OneDrive had turned the older spec files into reparse points, which Node
reports as symbolic links; Playwright then discovered only 1 of 18 tests. The final run therefore used a plain copy
of `frontend/e2e/` and the config (with a junction to the same `node_modules`) against the same running servers.
The test files are identical to the committed ones.

## Durability demonstrations (manual, demo mode, worker polling every 2 s, simulated processing 8 s)

**1. Worker down at the due time.** The worker was stopped at 10:14:26 UTC. A private schedule was due at 10:16:00.
The worker was restarted at 10:16:32 (33 s late). It claimed the job at 10:16:41 and completed it at 10:17:18 with
`SIM-3D92B3A5FC`; the simulator held exactly one remote copy. (Its `network_drop` fault did not fire, which is how
the single-chunk simulator bug was found; see PROGRESS.)

**2. Worker killed in the middle of a job.** A private schedule with the `network_drop` fault was due at 10:23:00.
Worker A uploaded it: the drop happened, the event `upload_resumed` was recorded with confirmed offset 0, and the
upload finished. Worker A was then force-killed at 10:23:08 while YouTube "processing" was in progress, leaving the
job queued at stage `processing` with `confirmed_offset` = total and `final_chunk_sent` = true. A new worker B
started at 10:23:51, continued at the processing stage, finalised and released it: state `completed`,
`SIM-230B75E18C`, one remote copy, **no second upload**. Timeline: created → approved → upload_started →
upload_resumed → uploaded → processed → completed.

**3. Browser closed.** The journey test closes its page about 3 minutes before the upload time and then only polls the
API; the worker uploaded on time and finished 38 s after the due time (final run above). An earlier full run
recorded completion 171 s after the page closed.

## Existing SignalSpend app: before and after

| Check | Before Project 4 | After Project 4 |
|---|---|---|
| `python -m pytest -q` (repo root) | 199 passed, 11 failed, 1 skipped | 201 passed, 9 failed, 1 skipped |
| `ruff check .` | All checks passed | All checks passed |
| `cd frontend && npm run check` | Pass | Pass |
| `npm run build` | First run fails (`SecurityFatalError`, Next.js 16.4.3 advisory); retry passes | Same |

The 9 failures after are a subset of the 11 before (Windows process groups, POSIX-only behaviour, SQLite locking,
Spark/JVM); the two Spark benchmark tests that failed before passed after. No new failure. Project 4 changes no
file outside `project4/`.

## Scripts that must refuse without the owner

| Run | Result |
|---|---|
| `python scripts/r2_smoke.py` without `P4_R2_*` | `BLOCKED — live integration not verified: P4_R2_* credentials are not set.` exit 2 |
| `r2_smoke.py` with dummy settings and stdin closed | Stops at the bucket-name prompt: "Cancelled: no confirmation was typed. Nothing was uploaded." exit 2, no network call |
| `python scripts/verify_live_youtube.py` against the demo stack | Refuses (server is in demo mode), exit 2 |

## Hosted demo (production, 2026-12-05)

<https://signalspend-publishing-studio.vercel.app> — Vercel project `signalspend-publishing-studio`, Neon database
`signalspend-publishing-db` (free plan), both new; the existing `signalspend-ai` project and its database were not
touched (it is not Git-connected, so the push to `main` did not redeploy it).

| Check | Result |
|---|---|
| Migrations from an operator machine (`alembic upgrade head`) | Head `0002`, 16 tables, `blob_objects.data` storage `e` (external), PostgreSQL 18.7 |
| `vercel deploy --prod` from the bundle (`scripts/build_vercel_bundle.py`) | Build and deploy READY (three times: initial; 15-minute cadence + pool reset; uploads in parts + shared rate limits) |
| Migration `0003` on Neon (before the third deploy) | `0002` → `0003` in 9 s; the one existing blob moved into `blob_parts`; `rate_limit_hits` created; parts stored `EXTERNAL` |
| `/health/live`, `/meta`, `/health/ready` | 200; meta reports `database-demo` storage and a periodic worker; ready: database ok, migrations `0002`, storage `database` |
| Tick without the secret | 401 `unauthenticated` |
| `python scripts/smoke.py --base <url>` | **13/13 PASS** (after one tick, so the worker is `online`), on both deployments |
| Full flow on production (throwaway account, deleted afterwards) | 231 KB MP4 `ready` straight after "complete" (8 s, 1280×720); preview `Range: bytes=0-1023` → 206; simulated channel connected; private schedule 4 minutes ahead; the first tick waited inside its 240 s budget and ran the upload, the second finished processing → `completed` with `SIM-7B8B22C52E` |
| GitHub Actions `workflow_dispatch` of `project4-worker-tick.yml` on `main` | Success in 10 s; endpoint answered `{"status":"ok","steps":1,…}`; readiness then showed the worker `online` |
| Large file on production (after the third deploy; throwaway account, deleted) | Init offered `part_size` 4,000,000; a 12,000,000-byte MP4 uploaded in 3 parts and verified (`ready`, 30 s) in 9.9 s; `Range: bytes=0-` → 206 `bytes 0-3999999/12000000`; a range across the part boundary → 206 with the right 20 bytes; suffix range → 206; whole-file GET → 416 `range_required`; scheduled 3 minutes ahead, then one GitHub-dispatched tick → `completed` (`SIM-A50F4AB5A6`) |
| Shared rate limit on production | 9 wrong logins for one email → 401 ×8, then 429 |
| Keep-alive job (`workflow_dispatch` with `keepalive=true`) | Both jobs succeeded; the `enable` API call returned success. Whether this prevents the 60-day pause cannot be observed yet |
| Scheduled (cron) runs | None observed when this was written (first slot 18:07 UTC passed without a run; GitHub often starts new schedules late) |

## Live integrations

| Check | Status |
|---|---|
| Google OAuth with a real client and channel | **BLOCKED — live integration not verified** |
| Real YouTube upload, processing, readback, thumbnail | **BLOCKED — live integration not verified** |
| Real Cloudflare R2 bucket (PUT/HEAD/GET/delete, CORS) | **BLOCKED — live integration not verified** |

They need the owner's Google Cloud project, an R2 bucket and explicit approval for one private test upload
(DEPLOYMENT.md). No external upload, paid service or deployment was made.
