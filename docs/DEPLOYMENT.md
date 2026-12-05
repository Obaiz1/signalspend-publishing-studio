# Deployment and owner setup

> **Status: BLOCKED — live integration not verified.** Live mode is implemented and tested against fakes, but has
> not been run against real Google, YouTube or Cloudflare accounts, and no live deployment exists. Before calling
> the app production-ready, an owner must complete the setup and the two live checks at the end.
>
> A **demo-mode** copy runs on Vercel at <https://signalspend-publishing-studio.vercel.app> (simulated YouTube, no
> Google or R2 access). See [Hosted demo on Vercel](#hosted-demo-on-vercel).

## Processes

| Process | Command | Port | Notes |
|---|---|---|---|
| PostgreSQL 17 | — | 5434 (local) | The only stateful service: data **and** the job queue |
| Migrations | `alembic upgrade head` | — | Run once per release, before API/worker start |
| API | `uvicorn publishing_studio.main:app --host 0.0.0.0 --port 8004 --proxy-headers` | 8004 | Stateless; can run more than one |
| Worker | `python -m publishing_studio.worker` | — | Long-running. Run one or more; jobs are claimed safely. Stops cleanly on SIGTERM (finishes the current step) |
| Web | `next start --port 3004` | 3004 | Serves pages and rewrites `/api/publishing/v1/*` to the API |

For live mode the worker must be an always-on process. Serverless cron is not a substitute there: it has
plan-dependent frequency and duration limits and would not survive a multi-minute upload. The hosted demo is the
one exception: its uploads are small and simulated, so a bounded "tick" called every few minutes is enough (see
[Hosted demo on Vercel](#hosted-demo-on-vercel)).

## Demo mode (local, no accounts needed)

See the README quick start (`docker compose up --build` or `python scripts/dev.py …`). Demo mode never contacts
Google or R2; it refuses `P4_ALLOW_REAL_UPLOADS=true`.

Use `http://localhost:3004`, not `http://127.0.0.1:3004`: the API accepts mutating requests only from the configured
origin (`P4_PUBLIC_ORIGIN`).

## Configuration reference

All settings are environment variables with the `P4_` prefix (`backend/src/publishing_studio/config.py`;
template: `.env.example`). The ones an operator usually sets:

| Variable | Demo default | Live |
|---|---|---|
| `P4_MODE` | `demo` | `live` |
| `P4_PUBLIC_ORIGIN` / `P4_API_ORIGIN` | `http://localhost:3004` / `http://localhost:8004` | HTTPS origins (required outside loopback). The session cookie gets `Secure` when the public origin is HTTPS |
| `P4_DATABASE_URL` | local dev database | Your database; the demo password is refused |
| `P4_TOKEN_ENCRYPTION_KEYS` | generated in `.data/` | Required. Comma-separated Fernet keys; first encrypts, all decrypt (rotation) |
| `P4_SESSION_SECRET` | generated in `.data/` | Required, ≥ 32 characters |
| `P4_GOOGLE_CLIENT_ID` / `_SECRET` / `_REDIRECT_URI` | — | Required |
| `P4_R2_ACCOUNT_ID` / `_ACCESS_KEY_ID` / `_SECRET_ACCESS_KEY` / `_BUCKET` / `_ENDPOINT` | — | Required (endpoint optional) |
| `P4_STORAGE_ORIGINS` | empty | Web **build** setting: the R2 endpoint origin, added to the CSP |
| `P4_ALLOW_REAL_UPLOADS` | `false` (forced) | `true` to let the worker upload; otherwise jobs stop with "real uploads disabled" |
| `P4_REGISTER_PER_HOUR` | 8 | Registrations per IP per hour (shared limiter in PostgreSQL) |
| `P4_WORKER_POLL_SECONDS` | 15 | How often an idle worker looks for due jobs |
| `P4_LATE_GRACE_MINUTES` | 60 | After this, a late public job is held instead of published |
| `P4_PUBLIC_STAGE_LEAD_MINUTES` | 30 | Lead time for YouTube-native release (`publish_at_time`) |
| Limits | 200 MiB video, 10 MiB photo, 2 MiB thumbnail, 10 photos/project, 500 MiB/account, 8 GiB total | `P4_MAX_*` |
| `P4_STORAGE_BACKEND` | `auto` (local disk) | `auto` (R2). `database` keeps demo media in PostgreSQL; refused in live mode |
| `P4_INLINE_VIDEO_VERIFY` | `false` | Verify videos inside the "complete" request instead of the worker (small files only) |
| `P4_WORKER_TICK_SECRET` | empty (route off) | ≥ 32 characters; enables `POST/GET /api/publishing/v1/internal/worker-tick` with `Authorization: Bearer …` |
| `P4_WORKER_TICK_BUDGET_SECONDS` / `P4_WORKER_PERIOD_MINUTES` | 240 / 0 | How long one tick may work / how often ticks come (shown in the UI; 0 = always-on worker) |
| `P4_CLIENT_IP_HEADER` | empty (socket peer) | Header with the real client IP, only behind a proxy that overwrites it (Vercel: `x-real-ip`) |

Secrets go only into the server environment. There are **no** `NEXT_PUBLIC_*` variables.

## Owner setup for live mode

### 1. Google Cloud (OAuth + YouTube Data API v3)

1. Create (or pick) a Google Cloud project and enable **YouTube Data API v3**.
2. OAuth consent screen: user type *External*, publishing status *Testing*; add the channel owners as **test users**.
   Add the scope `https://www.googleapis.com/auth/youtube.force-ssl` (the only scope the app requests).
3. Credentials → *OAuth client ID* → *Web application*. Authorised redirect URI, exactly:
   `https://<your-web-origin>/api/publishing/v1/channels/youtube/callback` (local: the `http://localhost:3004/…` value
   in `.env.example`). Put the client ID, secret and this URI in `P4_GOOGLE_*`.
4. Know the limits: in *Testing*, refresh tokens for these scopes expire after about 7 days, so users must
   reconnect weekly (the UI says so). Moving to *In production* needs Google's OAuth verification for the scope.
   The default upload quota is about 100 `videos.insert` calls per day per project (checked 2026-12-05); ask Google
   for more through the quota form if needed.
5. YouTube API Services policies apply: show what is uploaded, let users disconnect (the app revokes the token)
   and delete their data (Settings → Delete account).

### 2. Cloudflare R2 (private media storage)

1. Create a bucket (for example `signalspend-p4-media`). Keep it **private**: no public bucket URL, no custom domain.
2. Create an R2 API token scoped to **that bucket only**, with *Object Read & Write*. Put the account ID, access
   key ID, secret and bucket name into `P4_R2_*`.
3. Add a CORS rule so the browser can upload and preview directly (replace the origin):

   ```json
   [
     {
       "AllowedOrigins": ["https://studio.example.com"],
       "AllowedMethods": ["PUT", "GET", "HEAD"],
       "AllowedHeaders": ["content-type", "range"],
       "ExposeHeaders": ["ETag", "Content-Length", "Content-Range", "Accept-Ranges"],
       "MaxAgeSeconds": 3600
     }
   ]
   ```
4. Build the web app with `P4_STORAGE_ORIGINS=https://<account-id>.r2.cloudflarestorage.com` so the CSP allows it.
5. Optional: an object lifecycle rule that deletes `staging/` objects after 2 days (the app already cleans them up;
   this is a safety net).
6. Cost (snapshot, not re-verified): R2 Standard includes 10 GB-month, 1 M Class A and 10 M Class B operations per
   month and no egress fees; usage beyond that is billed. The app's 8 GiB global guardrail keeps a small
   deployment inside the free storage allowance. Check current pricing before enabling billing.

### 3. Secrets

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # P4_TOKEN_ENCRYPTION_KEYS
python -c "import secrets; print(secrets.token_urlsafe(48))"                                # P4_SESSION_SECRET
```

Store them in the host's secret store. Losing the encryption keys means every channel must reconnect; rotate by
putting the new key first and keeping the old one until `youtube_connections.key_version` shows only the new key.

## Hosting options

| Option | Fits | Notes |
|---|---|---|
| **One VM** (any provider) with `compose.yaml` + a TLS reverse proxy (Caddy/nginx) in front of port 3004 | Simplest; recommended for a first deployment | Change port bindings, set HTTPS origins and a real DB password. API and worker on the same private network; keep 8004 and 5434 off the public internet |
| Everything on Vercel + Neon, **demo mode only** | The hosted demo | See [Hosted demo on Vercel](#hosted-demo-on-vercel). Not for live mode: no always-on worker, 4.5 MB per request (worked around with parts), media in the database |
| Web on Vercel, API + worker on a container host, managed Postgres | Scales the web tier | The rewrite target (`P4_API_INTERNAL_URL`) must be reachable from Vercel; keep the worker always on; configure `FORWARDED_ALLOW_IPS` for the proxy addresses |

`compose.yaml` is written for local use: every port is bound to `127.0.0.1`, and the frontend container has a fixed
address so the API trusts `X-Forwarded-For` only from it (`FORWARDED_ALLOW_IPS`).

## Hosted demo on Vercel

A demo-mode copy for showing the product without installing anything. It never contacts Google or Cloudflare R2
(demo mode refuses both), and it is separate from the existing SignalSpend app: its own Vercel project and its own
database.

| Item | Value |
|---|---|
| URL | <https://signalspend-publishing-studio.vercel.app> |
| Vercel project | `signalspend-publishing-studio` (Hobby). The existing `signalspend-ai` project is not touched |
| Database | Neon PostgreSQL `signalspend-publishing-db` (free plan, `us-east-1`), connected only to this project |
| Web | Next.js, built from `frontend/` |
| API | One Python function (`deploy/vercel/api/index.py`) serving FastAPI; `vercel.json` rewrites `/api/publishing/v1/*` to it |
| Media | In the database (`blob_objects` + `blob_parts`, `P4_STORAGE_BACKEND=database`), behind the same signed URLs. Files above 4,000,000 bytes are uploaded in parts of that size and played back in ranges of at most that size, which keeps every request and response under Vercel's 4.5 MB limit |
| Worker | `POST /api/publishing/v1/internal/worker-tick`, protected by `P4_WORKER_TICK_SECRET`, called every 15 minutes by `.github/workflows/project4-worker-tick.yml` on `main` of [Obaiz1/signalspend-ai](https://github.com/Obaiz1/signalspend-ai/blob/main/.github/workflows/project4-worker-tick.yml) (copy: `deploy/github/project4-worker-tick.yml`), plus a daily Vercel cron as a backstop. 15, not 5: each tick wakes the database, and a 5-minute tick would use up Neon's free compute allowance mid-month (LIMITATIONS) |

**How a tick works** (`worker/tick.py`): heartbeat, maintenance, then run due jobs one at a time for up to
`P4_WORKER_TICK_BUDGET_SECONDS` (240 s, below the 300 s function limit). If the next job comes due within the
budget (for example the simulated processing check 10 s later), the tick waits for it, so one tick usually carries
an upload from start to finish. Ticks may overlap: claims use the same locks, leases and fencing as the
always-on worker. After each tick the API closes its pooled database connections, so an idle function instance
does not keep the database awake.

**Settings on the Vercel project (production):** `P4_MODE=demo`; `P4_PUBLIC_ORIGIN` and `P4_API_ORIGIN` = the URL
above; `P4_TOKEN_ENCRYPTION_KEYS`, `P4_SESSION_SECRET`, `P4_WORKER_TICK_SECRET` and `CRON_SECRET` (same value as
the tick secret) generated once and stored as sensitive variables; `P4_STORAGE_BACKEND=database`,
`P4_INLINE_VIDEO_VERIFY=true`, `P4_DATA_DIR=/tmp/p4`; limits `P4_MAX_VIDEO_BYTES=52428800` (50 MiB),
`P4_MAX_IMAGE_BYTES=4000000`, `P4_MAX_THUMBNAIL_BYTES=2000000`, 100 MiB per account, 600 MiB in total;
`P4_SIGNED_URL_SECONDS=1800` and `P4_UPLOAD_INTENT_MINUTES=30` (time to send a large file in parts);
`P4_SIM_PROCESSING_SECONDS=10`, `P4_PROCESSING_POLL_SECONDS=10`, `P4_HEARTBEAT_STALE_SECONDS=2700`,
`P4_PUBLIC_STAGE_LEAD_MINUTES=60`, `P4_WORKER_PERIOD_MINUTES=15`, `P4_CLIENT_IP_HEADER=x-real-ip`. The Neon
integration adds `DATABASE_URL_UNPOOLED`, which `api/index.py` uses (the API needs a direct connection, not the
pooler).

**On GitHub:** repository variable `P4_WORKER_TICK_URL` (the tick URL) and secret `P4_WORKER_TICK_SECRET`. The
same workflow has a weekly `keepalive` job (Monday 05:41 UTC, or by hand with the `keepalive` input) that
re-enables the workflow through the API, so GitHub's 60-day inactivity pause does not stop the schedule.

### Redeploying

```bash
# 1. Assemble a plain folder outside the repository (OneDrive placeholders confuse the Vercel CLI)
python scripts/build_vercel_bundle.py --out <new empty folder>
cd <that folder>
vercel link --yes --project signalspend-publishing-studio
# 2. Migrations, if the release adds any, BEFORE deploying: run `alembic upgrade head` from backend/ with
#    P4_DATABASE_URL set to DATABASE_URL_UNPOOLED (e.g. from `vercel env pull`; delete that file afterwards).
#    If connecting stalls for ~30 s per attempt, the local IPv6 route is broken: add `hostaddr=<IPv4>` to the URL.
# 3. Deploy
vercel deploy --prod
# 4. Check
python scripts/smoke.py --base https://signalspend-publishing-studio.vercel.app
```

### Taking it down

Delete the Vercel project `signalspend-publishing-studio` and the Neon resource `signalspend-publishing-db` in
the Vercel dashboard, then delete `.github/workflows/project4-worker-tick.yml` from `main` of Obaiz1/signalspend-ai and the GitHub variable
and secret. Nothing else depends on them.

## Live verification (owner only, each step needs explicit approval)

1. `python scripts/r2_smoke.py` with `P4_R2_*` set: types the bucket name to confirm, then presigned PUT → HEAD →
   presigned GET → unsigned GET refused → delete, all on a throwaway object. Without credentials it prints
   `BLOCKED — live integration not verified`.
2. `python scripts/verify_live_youtube.py` against a running live stack with `P4_ALLOW_REAL_UPLOADS=true`: sign in,
   pick the connected channel, type `UPLOAD ONE PRIVATE TEST VIDEO TO <channel title>`. It uploads one short
   synthetic clip as **private** (one call from the upload quota), then reports the video ID and status. Delete
   the test video in YouTube Studio afterwards.

## Production checklist

- [ ] Google project in place, consent screen lists the scope, redirect URI exact, test users added (or verified app)
- [ ] R2 bucket private, bucket-scoped token, CORS limited to the web origin, `P4_STORAGE_ORIGINS` set at build time
- [ ] `P4_MODE=live`, HTTPS origins, strong DB password, encryption keys and session secret from a secret store
- [ ] `alembic upgrade head` run; `/api/publishing/v1/health/ready` returns 200 with the worker `online`
- [ ] At least one worker always running, restarted on failure (`restart: unless-stopped` or a systemd unit)
- [ ] Database backups (point-in-time if possible); restore tested once
- [ ] API and database ports not reachable from the internet; TLS in front of the web origin
- [ ] `FORWARDED_ALLOW_IPS` set to the proxy address only, so rate limits see real client IPs
- [ ] `scripts/r2_smoke.py` passed (owner)
- [ ] `scripts/verify_live_youtube.py` passed with a private test video (owner), then `P4_ALLOW_REAL_UPLOADS=true`
- [ ] Logs collected; alerts on readiness failures and on schedules stuck in `needs_review`
- [ ] Read LIMITATIONS.md (single region, demo-only hosted storage, etc.)

## Rollback

- **Project 4 code:** this repository; in SignalSpend it lives only in `project4/` on branch
  `feat/project4-video-publishing`. To remove it there, do not merge the branch, or revert its commits
  (`git revert <sha>…`). The existing SignalSpend app does not depend on it.
- **A running deployment:** stop the worker first (it finishes the current step), then the API and web. Already
  uploaded videos stay on the users' channels; armed YouTube-native releases will still go public at their time
  unless cancelled in the app (worker running) or in YouTube Studio.
- **Database:** migrations are forward-only in practice; `alembic downgrade base` drops every Project 4 table
  (destroys data — back up first). The database is separate from the main app's.
- **Credentials:** delete the R2 token, and delete the OAuth client in Google Cloud (users can also remove access
  at myaccount.google.com → Security → Third-party access).
