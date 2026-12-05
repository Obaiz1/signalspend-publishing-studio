# Progress log

Branch `feat/project4-video-publishing`, based on `9c5f415`. All work on 2026-12-05. The branch is pushed to GitHub (not
merged). The only change on `main` is the hosted demo's scheduler workflow, which the owner authorised.

| Phase | What was done | Result |
|---|---|---|
| 0. Audit | Read the existing app (structure, stack, Basic-auth proxy, serverless rewrite, docs); ran its baseline gate | 199 passed / 11 failed / 1 skipped; ruff and `npm run check` pass; first `next build` fails the Next.js 16.4.3 advisory check (SOURCE_AUDIT) |
| 1. Research | Checked current YouTube Data API facts on official pages; licence metadata of the reference repos | 2026-11-02 privacy-default change and quota buckets reflected in the design (RESEARCH) |
| 2. Backend foundation | Settings (demo/live, fail closed), PostgreSQL schema + Alembic, Argon2id auth, sessions, CSRF, rate limits | Tests pass |
| 3. Media | Upload intents with atomic quota reservation, presigned/signed URLs, Pillow and ISO-BMFF verification, R2 and local adapters | Tests pass |
| 4. YouTube | OAuth (PKCE, single-use state), encrypted token vault, Google adapter (resumable upload), database-backed simulator with fault injection | Tests pass against fakes; live **BLOCKED** |
| 5. Scheduling + worker | State machine, time zones with DST, durable queue with leases/fencing/per-channel lock, release strategies, retries, quota wait, cancel/edit/disarm, account cleanup | First commit `2fa081d` (backend, worker, tests) |
| 6. Frontend | Next.js 16.5 studio: dashboard, projects wizard, media library, schedule wizard, calendar, queue, channels, settings, help; dark/light; responsive | `npm run check` and `npm run build` pass |
| 7. QA | Playwright + axe at 3 sizes, isolation, responsive, keyboard, full journey with the browser closed; worker restart demos; smoke and seed scripts | Bugs found and fixed (below) |
| 8. Docs and hand-off | This folder, README, deployment checklist, live-verification scripts | Live verification left to the owner |
| 9. Hosted demo (authorised) | Serverless support: media in PostgreSQL (`blob_objects`, migration `0002`), inline video verification, bounded worker tick behind a secret, client IP from `x-real-ip`, UI notices for the periodic worker; bundle script; new Vercel project + new Neon database; GitHub Actions schedule on `main` | 138 backend tests pass; production smoke 13/13; full publish flow completed on production; GitHub-triggered tick succeeded |
| 10. Hosted demo limits lifted | Uploads in 4 MB parts and range-capped previews (videos up to 50 MiB, `blob_parts`), rate limits shared in PostgreSQL (`rate_limit_hits`), migration `0003` (moves existing blobs), weekly keep-alive job against GitHub's 60-day pause, scripts client uploads in parts | 143 backend tests pass; 12 MB video uploaded, previewed and published on production; smoke 13/13; keep-alive run succeeded |

## Bugs found during QA and fixed

| Bug | Found by | Fix |
|---|---|---|
| Polling stopped after the first refresh, so "Verifying…" never changed to "Verified" without reloading | Journey test | `useApi` re-arms its timer after every reload (`lib/hooks.ts`) |
| Simulated `network_drop` never fired for files smaller than one chunk | Manual restart demo | Simulator drops at a 256 KiB boundary (possibly 0 bytes); regression test `test_network_drop_on_a_single_chunk_upload_resumes_from_zero` |
| Queue group filter applied after `LIMIT`, hiding later scheduled rows behind cancelled ones | Code review, proven with a failing test | The derived group is filtered before the limit is counted (no SQL `LIMIT`); `test_group_filter_is_applied_before_the_limit` |
| Light-theme badges and eyebrows below 4.5:1 contrast | axe | Darker light tokens for teal, amber, ok |
| Skip link did not move focus into the page | Keyboard test | `main` has `tabIndex=-1` |
| Calendar day cells: accessible name differed from the visible label; faint out-of-month numbers | axe | Screen-reader date text, no `aria-label`, no opacity |
| `/publish/new` empty state and not-found pages had no `h1` | axe | `PageHead` and `Empty page` |
| Horizontal scrolling at 320–390 px on Channels (long scope URL) | Responsive test | `code { overflow-wrap: anywhere }` |
| Live scripts would print a traceback when stdin closed early (Windows `NUL` passes `isatty()`) | Code review | Catch `EOFError` and exit 2 with a clear message |

## Not done (see LIMITATIONS)

- Live Google/YouTube and R2 verification — **BLOCKED — live integration not verified** (needs the owner's accounts and approval).
- No live-mode deployment. The hosted demo runs in demo mode only.
- The existing app's Next.js advisory is reported, not fixed (its lock file is off-limits without approval).
