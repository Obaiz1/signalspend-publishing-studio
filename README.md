# SignalSpend AI — Video Publishing Studio (Project 4)

Automated product-video scheduling and YouTube publishing. A seller creates a product project, uploads photos
from several angles, hands a brief to any external video tool, uploads the finished MP4, connects their own YouTube
channel with Google OAuth 2.0 and schedules the upload. A durable background worker uploads it at the chosen time
**with the browser closed**, then reports the real result.

**Live demo:** <https://signalspend-publishing-studio.vercel.app> (demo mode: simulated YouTube, no real uploads) ·
**Project report:** [REPORT.md](REPORT.md) · **All documents:** [docs/](docs/)

This repository is the standalone home of Project 4 of SignalSpend AI. It was built in the
[SignalSpend repository](https://github.com/Obaiz1/signalspend-ai/tree/feat/project4-video-publishing/project4) (folder `project4/`, branch `feat/project4-video-publishing`), and its full commit
history is kept here. Paths in older documents and commit messages that start with `project4/` refer to that
folder, which is the root of this repository. The app does not depend on the rest of SignalSpend; it uses its own
ports (web 3004, API 8004, Postgres 5434), dependencies and lock files.

| | |
|---|---|
| **Report** | [REPORT.md](REPORT.md) — what was built, requirement status, test results, deployment and limits in one page |
| **Status** | Demo mode is fully working end to end and tested. Live Google/YouTube and Cloudflare R2 adapters are implemented and tested against fakes, but **BLOCKED — live integration not verified** (no credentials or owner approval were available). |
| **Hosted demo** | <https://signalspend-publishing-studio.vercel.app> — demo mode on Vercel + Neon (simulated YouTube, videos up to 50 MiB, uploads start about 15–30 minutes after the chosen time). See [DEPLOYMENT](docs/DEPLOYMENT.md#hosted-demo-on-vercel) and [LIMITATIONS](docs/LIMITATIONS.md#hosted-demo-vercel--neon). |
| **Stack** | FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 17 · Argon2id · Fernet · boto3 (R2) · httpx · Next.js 16 · React 19 · Playwright + axe |
| **Tests** | 143 backend tests (real PostgreSQL) · 18 browser tests across desktop/tablet/mobile with axe (4 skipped by design) · smoke script. See [docs/TEST_EVIDENCE.md](docs/TEST_EVIDENCE.md). |

![The hosted demo's landing page](docs/screenshots/hosted-landing.png)

![Dashboard after a completed upload](docs/screenshots/14-dashboard-after-publish.png)

## What it does

- **Accounts and projects**: email + password (Argon2id), opaque session cookies, CSRF protection, per-user isolation.
- **Product media**: up to 10 photos per project labelled by angle (front, back, left, right, top, detail, in use),
  reordering, custom thumbnails, and a finished MP4 that is verified on the server (container, codecs, duration, size).
- **External video handoff**: the studio does *not* generate video. It writes a copyable brief from the product details
  and photos; you make the video elsewhere and upload the MP4.
- **YouTube channel connection**: Google OAuth 2.0 web-server flow with PKCE, single-use state bound to your session,
  encrypted refresh tokens (Fernet with key rotation), channel verification, reconnect and disconnect impact.
- **Scheduling**: title, description, tags, category, thumbnail, visibility, made-for-kids, altered/synthetic content
  disclosure, time zone aware date and time (DST gaps and repeats handled), explicit confirmation for public videos.
- **Durable worker**: PostgreSQL queue (`FOR UPDATE SKIP LOCKED`, leases with fencing), resumable uploads that survive
  network drops and restarts, retries with backoff, quota waits, honest states ("Published" only after YouTube confirms).
- **Tracking**: dashboard, calendar, queue with filters, per-schedule timeline and worker attempts, edit, reschedule,
  cancel and delete with the right semantics for local and already-uploaded videos.

## Quick start (demo mode, no keys needed)

Demo mode uses a **simulated** YouTube channel and local private file storage. Nothing leaves your machine and
every result is labelled SIMULATED (IDs start with `SIM-` and never link to youtube.com).

### Option A — Docker Compose

```bash
git clone https://github.com/Obaiz1/signalspend-publishing-studio.git
cd signalspend-publishing-studio
cp .env.example .env          # Windows PowerShell: Copy-Item .env.example .env
docker compose up --build
```

Open <http://localhost:3004>. Use `localhost`, not `127.0.0.1`: the API checks the browser's Origin header.
If you already run the dev Postgres container on port 5434, stop it first (`docker stop p4-postgres-dev`).

### Option B — local processes (Python 3.12, Node 20.9+, Docker for Postgres)

```bash
cd signalspend-publishing-studio
python scripts/dev.py setup     # venv from the lock file, npm ci, sample media
python scripts/dev.py db        # Postgres 17 on 127.0.0.1:5434 (dev-only credentials)
python scripts/dev.py migrate   # alembic upgrade head
python scripts/dev.py up        # API :8004 + worker + web :3004, Ctrl+C stops all
```

Optional demo data (a project with 7 photos, a verified video and four schedules):

```bash
python scripts/seed_demo.py --email demo@example.com    # prints a generated password
python scripts/smoke.py                                  # 13 quick end-to-end checks
```

## Live mode (real YouTube and Cloudflare R2)

Live mode needs your own Google Cloud OAuth client and a private R2 bucket. It **refuses to start** if anything is
missing or unsafe. Step-by-step owner setup is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). A real upload additionally
needs `P4_ALLOW_REAL_UPLOADS=true` *and* the owner running the interactive check `scripts/verify_live_youtube.py`.

## Tests

```bash
cd backend && .venv/Scripts/python -m pytest -q && .venv/Scripts/python -m ruff check .   # macOS/Linux: .venv/bin/python
cd frontend && npm run check && npm run build
cd frontend && npx playwright test        # needs the demo stack running (Microsoft Edge channel)
```

The browser tests need the demo stack running with a raised registration limit (`P4_REGISTER_PER_HOUR=500`),
because they create many accounts from one IP. If the repository sits in a **OneDrive** folder, Playwright skips
OneDrive's placeholder files and Docker cannot build from them; see [LIMITATIONS](docs/LIMITATIONS.md).

## Documentation

| Document | Contents |
|---|---|
| [REPORT](REPORT.md) | Project report: summary, live demo, requirement status, results, limits |
| [SOURCE_AUDIT](docs/SOURCE_AUDIT.md) | What was inspected in the SignalSpend repository and its baseline before Project 4 |
| [RESEARCH](docs/RESEARCH.md) | Provider facts (checked 2026-12-05), reference projects, licences, reuse decisions |
| [REQUIREMENTS_TRACEABILITY](docs/REQUIREMENTS_TRACEABILITY.md) | R01–R10 → code → tests → status |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Components, data model, sequences and the schedule state machine (Mermaid) |
| [ADR](docs/ADR.md) | Key decisions: isolated app, DB queue, native scheduling, auth |
| [DESIGN_SYSTEM](docs/DESIGN_SYSTEM.md) · [UI_JOURNEYS](docs/UI_JOURNEYS.md) | Tokens, components, accessibility rules, user journeys |
| [API_CONTRACT](docs/API_CONTRACT.md) · [DATA_DICTIONARY](docs/DATA_DICTIONARY.md) | HTTP API and database tables |
| [SECURITY_PRIVACY](docs/SECURITY_PRIVACY.md) | Threat model, controls, data retention and deletion |
| [DEPLOYMENT](docs/DEPLOYMENT.md) | Google Cloud and R2 setup, hosting options, the hosted demo on Vercel, rollback |
| [TEST_EVIDENCE](docs/TEST_EVIDENCE.md) | Commands run and their actual results |
| [LIMITATIONS](docs/LIMITATIONS.md) | Known limits and what is not verified |
| [DEMO_SCRIPT](docs/DEMO_SCRIPT.md) · [PROGRESS](docs/PROGRESS.md) | Walkthrough for a live demo · build log |
