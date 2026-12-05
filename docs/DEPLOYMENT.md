# Deployment and owner setup

> **Status: BLOCKED — live integration not verified.** Everything below the demo section is implemented and
> tested against fakes, but has not been run against real Google, YouTube or Cloudflare accounts. Nothing has been
> deployed. Before calling the app production-ready, an owner must complete the setup and the two live checks at
> the end.

## Processes

| Process | Command | Port | Notes |
|---|---|---|---|
| PostgreSQL 17 | — | 5434 (local) | The only stateful service: data **and** the job queue |
| Migrations | `alembic upgrade head` | — | Run once per release, before API/worker start |
| API | `uvicorn publishing_studio.main:app --host 0.0.0.0 --port 8004 --proxy-headers` | 8004 | Stateless; can run more than one |
| Worker | `python -m publishing_studio.worker` | — | Long-running. Run one or more; jobs are claimed safely. Stops cleanly on SIGTERM (finishes the current step) |
| Web | `next start --port 3004` | 3004 | Serves pages and rewrites `/api/publishing/v1/*` to the API |

The worker must be an always-on process. Serverless cron (for example Vercel cron jobs) is not a substitute: it has
plan-dependent frequency and duration limits and would not survive a multi-minute upload.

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
| `P4_REGISTER_PER_HOUR` | 8 | Registrations per IP per hour (in-process limiter) |
| `P4_WORKER_POLL_SECONDS` | 15 | How often an idle worker looks for due jobs |
| `P4_LATE_GRACE_MINUTES` | 60 | After this, a late public job is held instead of published |
| `P4_PUBLIC_STAGE_LEAD_MINUTES` | 30 | Lead time for YouTube-native release (`publish_at_time`) |
| Limits | 200 MiB video, 10 MiB photo, 2 MiB thumbnail, 10 photos/project, 500 MiB/account, 8 GiB total | `P4_MAX_*` |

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
| Web on Vercel, API + worker on a container host, managed Postgres | Scales the web tier | The rewrite target (`P4_API_INTERNAL_URL`) must be reachable from Vercel; keep the worker always on; configure `FORWARDED_ALLOW_IPS` for the proxy addresses |

`compose.yaml` is written for local use: every port is bound to `127.0.0.1`, and the frontend container has a fixed
address so the API trusts `X-Forwarded-For` only from it (`FORWARDED_ALLOW_IPS`).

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
- [ ] Read LIMITATIONS.md (in-process rate limiter, single-region, etc.)

## Rollback

- **Project 4 code:** it lives only in `project4/` on branch `feat/project4-video-publishing`. To remove it, do not
  merge the branch, or revert its commits (`git revert <sha>…`). The existing SignalSpend app does not depend on it.
- **A running deployment:** stop the worker first (it finishes the current step), then the API and web. Already
  uploaded videos stay on the users' channels; armed YouTube-native releases will still go public at their time
  unless cancelled in the app (worker running) or in YouTube Studio.
- **Database:** migrations are forward-only in practice; `alembic downgrade base` drops every Project 4 table
  (destroys data — back up first). The database is separate from the main app's.
- **Credentials:** delete the R2 token, and delete the OAuth client in Google Cloud (users can also remove access
  at myaccount.google.com → Security → Third-party access).
