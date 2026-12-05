# Known limitations

Honest list as of 2026-12-05. "Not verified" means the code path exists and is tested against fakes or the
simulator, but has not run against the real service.

## Blocked: live integrations not verified

| Area | State | What closes it |
|---|---|---|
| Google OAuth consent, token exchange, `channels.list` | **BLOCKED — live integration not verified.** Tested with a fake Google (`tests/test_google_adapter.py`, `tests/test_oauth.py`) | Owner creates the OAuth client (DEPLOYMENT §1) and connects a channel in live mode |
| YouTube resumable upload, processing, privacy/`publishAt` readback, thumbnails | **BLOCKED — live integration not verified.** Tested against the simulator and a fake HTTP server | Owner runs `scripts/verify_live_youtube.py` (private test video, one quota call) |
| Cloudflare R2 presigned PUT/GET, HEAD, copy, delete, CORS | **BLOCKED — live integration not verified.** Adapter tested offline with botocore's Stubber (`tests/test_r2_storage.py`) | Owner runs `scripts/r2_smoke.py` against a private bucket |
| Hosting (live mode) | No live deployment. A **demo-mode** copy runs on Vercel + Neon (see below); it never contacts Google or R2 | Owner picks a host for live mode (DEPLOYMENT) |

No external upload or paid subscription was made. The only deployment is the demo-mode hosted demo, which the
owner authorised; it uses the free Vercel Hobby and Neon plans.

## Design limits

- **Rate limits live in PostgreSQL** (`rate_limit_hits`, sliding window, keys stored as SHA-256 hashes), so every API
  instance enforces the same limits and restarts do not reset them. Each counted attempt is one small write; under
  very heavy traffic a dedicated store (Redis) would be cheaper.
- **Registration reveals whether an email is registered** (409 `email_taken`). This is a deliberate usability
  trade-off, mitigated only by the registration rate limit. Login does not reveal it.
- **No email features:** no email verification, no password reset by email, no notifications. A user who forgets
  the password needs an operator.
- **One channel per connection.** If the Google account has several channels, consent is refused as
  `ambiguous_channel`; the user must choose a single channel (brand account) at Google's account picker.
- **Per-channel upload serialisation depends on leases.** Claims are serialised with an advisory lock and a
  re-check of running uploads, but a worker that stalls for longer than its lease (5 minutes) without renewing it
  lets another upload to that channel start.
- **Video verification holds the asset row locked** while the worker downloads and parses the file (up to
  200 MiB). Other edits to that asset wait until it finishes.
- **No orphan sweep of the bucket.** Cleanup deletes the objects the database knows about (finished, aborted and
  expired uploads; deleted assets and accounts). Objects that were never recorded are not found by listing the
  bucket; an R2 lifecycle rule on `staging/` is recommended as a safety net.
- **Videos already on YouTube are never deleted by the app**, including on account deletion. They belong to the
  user's channel; the user removes them in YouTube Studio.
- **Size limits:** 200 MiB per video, 2 MiB per thumbnail (YouTube allows much more), 500 MiB per account, 8 GiB in
  total. They are settings, kept small for cost control.
- **The schedule list reads all of a user's schedules in the requested range** and filters the derived status
  group in Python before counting the limit. Fine for hundreds of schedules per user; a very large account would
  need the group stored as a column and filtered in SQL.
- **Demo storage is local disk** (`.data/` at the repository root), or the database on the hosted demo. Both are for demos and tests only.
- **Single time source:** schedules depend on the server clock; hosts must run NTP.
- **Late public releases are held, not published** after `P4_LATE_GRACE_MINUTES` (60). This is intentional, but it
  means a long worker outage needs the user to reschedule.

## Hosted demo (Vercel + Neon)

<https://signalspend-publishing-studio.vercel.app> runs in demo mode on free plans. Its limits come from the
platform, not the app:

- **No always-on worker.** A GitHub Actions schedule calls the protected worker tick every 15 minutes (plus a daily
  Vercel cron as a backstop). GitHub runs schedules late or skips them under load, so an upload usually starts
  15–30 minutes after the chosen time, not on the minute. The UI says so on the composer, dashboard and settings.
  A public release more than 60 minutes late is held, as everywhere.
- **Why 15 minutes, not 5:** each tick wakes the database, and Neon's free plan sleeps only after 5 idle minutes and
  allows 100 compute-hours a month. A 5-minute tick would keep it awake all month (about 186 compute-hours at
  0.25 CU) and the database would stop mid-month. Every 15 minutes uses roughly a third of that.
- **GitHub pauses scheduled workflows after 60 days without repository activity.** A weekly keep-alive job in the
  same workflow re-enables it through the GitHub API, the method keepalive actions use. Whether that holds off the
  pause can only be confirmed once 60 quiet days pass; if uploads stop, re-enable the workflow in the Actions tab.
- **File sizes:** Vercel limits one request or response body to 4.5 MB. The browser therefore uploads videos in
  parts of 4,000,000 bytes and the player fetches them in ranges of at most that size, which allows videos up to
  50 MiB. Photos are fetched whole by `<img>`, so they stay at 4,000,000 bytes or less. Storage caps: 100 MiB per
  account and 600 MiB in total (the free database has 1 GB). A video cannot be downloaded in one request (the API
  answers 416 `range_required`); it can only be played.
- **Media is stored in PostgreSQL** (`blob_objects` + `blob_parts`). Fine for a demo; not a design for real use.
- **Client IPs** come from Vercel's `x-real-ip` header (`P4_CLIENT_IP_HEADER`).
- **Cold starts:** the first request after a quiet period takes a few seconds (function start + database wake-up).

## Front end

- Field errors are announced (`role="alert"`) but focus is not moved to the first error automatically.
- Pages are client-rendered; there is no server-side rendering of user data (by design, so cookies stay
  first-party through the rewrite).
- The Content-Security-Policy allows `'unsafe-inline'` for scripts and styles (needed by the pre-paint theme script
  and Next.js inline bootstrapping; no nonces). Other directives are strict (`default-src 'self'`,
  `frame-ancestors 'none'`, `object-src 'none'`). A nonce-based CSP would remove this.
- Must be opened as `http://localhost:3004` locally, not `127.0.0.1` (Origin check).
- Browser tests use the Microsoft Edge channel, because Playwright's bundled Chromium cannot decode H.264 for the
  video preview.

## Engineering

- Both images build and start (TEST_EVIDENCE), but the complete `docker compose up` stack was not run end to end
  on this machine; the same flows were tested with the local-process stack (`scripts/dev.py`).
- The backend image installs the full lock file, which includes test tools (pytest, Pygments); a separate runtime
  lock would trim it.
- The frontend image is 884 MB (full `node_modules` minus dev dependencies). Next.js `output: "standalone"` would
  make it much smaller; not done yet.

- Python code passes `ruff check` (rules E, F, I, B, UP); `ruff format` is not enforced.
- The browser tests need `P4_REGISTER_PER_HOUR` raised (they register many accounts from one IP).
- **OneDrive folders break two tools.** OneDrive turns synced files into reparse points. Node 24 reports them as
  symbolic links, so Playwright's test discovery silently skips them (`npx playwright test --list` showed 1 of 18
  tests), and Docker BuildKit refuses them ("invalid file request Dockerfile"). Work from a clone outside OneDrive,
  or run the tests and the image build from a plain copy, as was done for TEST_EVIDENCE.
- On Windows, `isatty()` is true for `NUL`, so the live scripts' terminal check can be passed with `< NUL`; they then
  stop cleanly at the first prompt ("Cancelled: no confirmation was typed") without contacting any service.
- The existing SignalSpend app's Next.js 16.4.3 has a published security advisory (its first `next build` fails the
  advisory check). Project 4 uses 16.5.0. The existing app was not upgraded, because its lock file must not be
  changed without the owner's approval.
