# Project report — SignalSpend AI Video Publishing Studio (Project 4)

Status as of 5 December 2026.

| | |
|---|---|
| **Live demo** | <https://signalspend-publishing-studio.vercel.app> — demo mode: YouTube is simulated, nothing is uploaded to a real channel |
| **Source** | This repository (full history). Originally built as `project4/` in [Obaiz1/signalspend-ai](https://github.com/Obaiz1/signalspend-ai/tree/feat/project4-video-publishing/project4) |
| **Detailed documents** | [docs/](docs/) — index at the end of this report |

## 1. Summary

The studio lets a seller schedule product videos to their own YouTube channel. They create a product project,
upload photos from several angles, copy a brief into whichever video tool they use, upload the finished MP4,
connect YouTube with Google OAuth and pick a date and time. A background worker then uploads the video at that
time **with the browser closed** and reports what actually happened.

Everything works end to end in demo mode, locally and on the hosted demo, and is covered by automated tests.
Real Google/YouTube and Cloudflare R2 connections are built and tested against fakes, but have **not** been run
against the real services: **BLOCKED — live integration not verified** (no owner credentials or approval).

## 2. What a user can do

1. Register and sign in (email and password).
2. Create a product project with details and up to 10 photos tagged by angle (front, back, sides, top, detail,
   in use), reorder them and preview them.
3. Copy a generated brief (product facts and every reference photo) into an external video tool. The studio does
   not generate video itself.
4. Upload the finished MP4. The server checks the container, codecs, resolution and duration before it can be
   scheduled, and the video can be played back in the page.
5. Connect a YouTube channel (simulated consent screen in demo mode).
6. Schedule: title, description, tags, category, thumbnail, visibility, made-for-kids, synthetic-content
   disclosure, and a time-zone-aware date and time. Public videos need an extra confirmation.
7. Track everything on the dashboard, calendar and queue; edit, reschedule, cancel or delete; see every worker
   attempt. A video is shown as "Published" only after YouTube confirms it is public.

## 3. The live demo

<https://signalspend-publishing-studio.vercel.app>

![Hosted demo landing page](docs/screenshots/hosted-landing.png)

- **What is real:** accounts, projects, photo and video uploads with server-side verification, previews,
  scheduling, the worker, all state tracking.
- **What is simulated:** YouTube. Results carry `SIM-` IDs and never link to youtube.com.
- **Hosting:** Vercel (web + one Python function for the API) and a Neon PostgreSQL database, both on free plans,
  both created only for this project.
- **Worker:** there is no always-on process on Vercel. A GitHub Actions schedule calls a protected "worker tick"
  every 15 minutes, so uploads start about **15–30 minutes after** the chosen time rather than on the minute.
- **Limits:** videos up to 50 MiB (uploaded in 4 MB parts to fit Vercel's request limit), photos up to 4 MB,
  100 MiB per account. The first request after a quiet period takes a few seconds.

Details: [DEPLOYMENT § Hosted demo on Vercel](docs/DEPLOYMENT.md#hosted-demo-on-vercel) and
[LIMITATIONS § Hosted demo](docs/LIMITATIONS.md#hosted-demo-vercel--neon).

## 4. How it is built

| Part | Technology | Role |
|---|---|---|
| Web | Next.js 16, React 19 | Studio pages; calls the API on the same origin |
| API | FastAPI, SQLAlchemy 2, Pydantic | Accounts, projects, media, channels, schedules |
| Worker | Python | Runs due jobs from a queue in PostgreSQL with row locks, leases and fencing, so two workers never upload the same video and a crash resumes instead of duplicating |
| Database | PostgreSQL (Alembic migrations) | All data **and** the job queue |
| Storage | Cloudflare R2 (live) · local disk (local demo) · PostgreSQL in 4 MB parts (hosted demo) | Private media behind short-lived signed URLs |
| YouTube | YouTube Data API v3, resumable upload (live) · database-backed simulator (demo) | Upload, processing checks, privacy and release |

Diagrams, sequences and the schedule state machine: [ARCHITECTURE](docs/ARCHITECTURE.md). Key decisions:
[ADR](docs/ADR.md).

## 5. Requirement status

| ID | Requirement | Status |
|---|---|---|
| R01 | Registration, login, projects | **Done** |
| R02 | Multiple product angles and product details | **Done** |
| R03 | Google OAuth and secure token storage | **Done (demo); live BLOCKED** |
| R04 | Hand-off to an external video tool and finished-video upload | **Done** |
| R05 | Cloudflare R2 storage | **Done (demo); live BLOCKED** |
| R06 | Background upload at the scheduled date and time | **Done** |
| R07 | Title, description, tags, thumbnail, visibility (+ made-for-kids, synthetic-media disclosure) | **Done (demo); live BLOCKED** |
| R08 | Automated YouTube upload and link | **Done (demo); live BLOCKED** — no real video ID exists |
| R09 | Dashboard, library, edit/delete scheduled posts | **Done** |
| R10 | Scheduled / pending / success / failed and published lists | **Done** |

"Done (demo); live BLOCKED" means implemented, tested in demo mode and against fake providers, but never run
against the real service. Every requirement mapped to its code and tests:
[REQUIREMENTS_TRACEABILITY](docs/REQUIREMENTS_TRACEABILITY.md).

## 6. Testing and verification

| Check | Result |
|---|---|
| Backend tests (pytest, real PostgreSQL) | **143 passed**, 0 failed |
| Backend lint (ruff) | Pass |
| Frontend types + lint, production build | Pass |
| Browser tests (Playwright + axe, desktop/tablet/mobile) | 14 passed, 4 skipped by design, 0 failed — last run before the hosted-demo changes, not re-run since |
| Smoke script against the live demo | 13/13 checks passed |
| Full flow on the live demo | Video uploaded and verified, previewed, scheduled, then published by the worker tick (`completed`, `SIM-` ID) |
| Large file on the live demo | 12 MB video uploaded in 3 parts, verified in 9.9 s, previewed in ranges, published |
| Scheduler | GitHub-triggered tick reached the demo and ran due work; keep-alive job succeeded |
| Docker | Both images build and start |
| Existing SignalSpend app | Unchanged by Project 4 (empty diff outside `project4/`) |

Commands and raw results: [TEST_EVIDENCE](docs/TEST_EVIDENCE.md). Screenshots: [docs/screenshots/](docs/screenshots/).

## 7. Security and privacy

- Passwords hashed with Argon2id; opaque session cookies (HttpOnly, SameSite, Secure on HTTPS); CSRF protection
  and Origin checks on every change.
- Google tokens encrypted at rest (Fernet, key rotation), never sent to the browser, erased on disconnect or
  account deletion.
- Every query is scoped to its owner; a second account gets 404 for everything that is not theirs (tested).
- Media is private and reached only through short-lived signed URLs; uploads are verified on the server.
- Rate limits shared by all API instances; limiter keys stored only as hashes.
- No secrets in the browser bundle (no `NEXT_PUBLIC_*` variables). Live mode refuses to start with missing or
  unsafe settings; demo mode cannot contact Google or R2.

Threat model and data retention: [SECURITY_PRIVACY](docs/SECURITY_PRIVACY.md).

## 8. Limitations and open items

- **Live Google/YouTube and Cloudflare R2: BLOCKED — live integration not verified.** Closing this needs the
  owner's Google Cloud OAuth client, a private R2 bucket, and the two owner-run checks
  (`scripts/r2_smoke.py`, `scripts/verify_live_youtube.py`).
- **Hosted demo timing:** uploads start 15–30 minutes late, and GitHub can delay or skip scheduled runs.
- **Hosted demo storage:** media kept in PostgreSQL is fine for a demo, not for real use.
- No email features (verification, password reset by email, notifications).

Full list: [LIMITATIONS](docs/LIMITATIONS.md).

## 9. Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI app, worker, Alembic migrations, 143 tests |
| `frontend/` | Next.js studio and Playwright browser tests |
| `scripts/` | Local dev runner, demo seeding, smoke test, owner-only live checks, Vercel bundle builder |
| `deploy/vercel/` | Vercel function entry point, `vercel.json`, pinned runtime requirements |
| `deploy/github/` | Copy of the scheduler workflow (the active one runs from Obaiz1/signalspend-ai) |
| `docs/` | Every report listed below, plus screenshots |
| `compose.yaml`, `.env.example` | Local Docker stack and configuration template |

## 10. Documents

| Document | Contents |
|---|---|
| [README](README.md) | Quick start, tests, overview |
| [SOURCE_AUDIT](docs/SOURCE_AUDIT.md) | What was inspected in the SignalSpend repository and its baseline |
| [RESEARCH](docs/RESEARCH.md) | Provider facts, reference projects, licences, reuse decisions |
| [REQUIREMENTS_TRACEABILITY](docs/REQUIREMENTS_TRACEABILITY.md) | R01–R10 → code → tests → status |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Components, data model, sequences, state machine |
| [ADR](docs/ADR.md) | Architecture decisions |
| [DESIGN_SYSTEM](docs/DESIGN_SYSTEM.md) | Design tokens, components, accessibility rules |
| [UI_JOURNEYS](docs/UI_JOURNEYS.md) | User journeys through the studio |
| [API_CONTRACT](docs/API_CONTRACT.md) | HTTP API |
| [DATA_DICTIONARY](docs/DATA_DICTIONARY.md) | Database tables and columns |
| [SECURITY_PRIVACY](docs/SECURITY_PRIVACY.md) | Threat model, controls, retention and deletion |
| [DEPLOYMENT](docs/DEPLOYMENT.md) | Owner setup for live mode, hosting options, the hosted demo, rollback |
| [TEST_EVIDENCE](docs/TEST_EVIDENCE.md) | Commands run and their actual results |
| [LIMITATIONS](docs/LIMITATIONS.md) | Known limits and what is not verified |
| [PROGRESS](docs/PROGRESS.md) | Phases, bugs found and fixed |
| [DEMO_SCRIPT](docs/DEMO_SCRIPT.md) | A walkthrough for presenting the demo |
