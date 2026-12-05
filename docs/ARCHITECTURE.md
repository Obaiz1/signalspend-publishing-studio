# Architecture

## Components

```mermaid
flowchart LR
  subgraph Browser
    UI[Next.js pages<br/>React 19]
  end
  subgraph "project4 (same machine or private network)"
    WEB[Next.js server :3004<br/>same-origin rewrite /api/publishing/v1/*]
    API[FastAPI API :8004<br/>auth · projects · media · channels · schedules]
    WK[Worker process<br/>python -m publishing_studio.worker]
    DB[(PostgreSQL 17<br/>data + durable job queue)]
  end
  subgraph "External (live mode only)"
    G[Google OAuth 2.0]
    YT[YouTube Data API v3<br/>resumable upload]
    R2[(Cloudflare R2<br/>private bucket)]
  end
  UI -->|pages, API calls with cookie + CSRF| WEB
  WEB -->|rewrite| API
  UI -->|presigned PUT / GET<br/>media bytes only| R2
  API --> DB
  WK --> DB
  API -->|code exchange, channels.list| G
  WK -->|refresh token| G
  WK -->|videos.insert / list / update, thumbnails.set| YT
  WK -->|HEAD, ranged GET, copy, delete| R2
  API -->|presign, HEAD, copy| R2
```

In **demo mode**, Google, YouTube and R2 are replaced by a simulated provider (state kept in PostgreSQL so the API
and worker agree) and by local HMAC-signed blob storage served by the API (`/media/blob/{token}`).

**Hosted demo (serverless).** On Vercel there is no shared disk and no always-on process, so the same code runs
with three switches: media bytes go to PostgreSQL in 4 MB parts behind the same signed URLs, so uploads and
previews fit the platform's request limit (`P4_STORAGE_BACKEND=database`), videos are verified inside the "complete" request (`P4_INLINE_VIDEO_VERIFY`),
and the worker loop runs as a bounded tick (`worker/tick.py`) that a scheduler calls through
`/internal/worker-tick` with a bearer secret. Claims, leases and fencing are unchanged, so overlapping ticks are
safe. Details: DEPLOYMENT § Hosted demo on Vercel.

### Backend modules (`backend/src/publishing_studio/`)

| Module | Responsibility |
|---|---|
| `config.py` | Typed `P4_*` settings; live mode fails closed; demo keys generated once and shared atomically |
| `security.py` | Argon2id, session tokens, CSRF (HMAC), Origin checks, rate limiter, log redaction |
| `auth/` | Register, login, logout, profile, password, account deletion |
| `projects/` | Product projects, photo ordering, external video brief |
| `media/` | Upload intents, presigned URLs, verification (`verify.py`: Pillow + ISO-BMFF walker), storage adapters (`storage.py`) |
| `youtube/` | OAuth flow and token vault (`service.py`), provider interface (`provider.py`), Google adapter (`google.py`), simulator (`simulated.py`), channel routes |
| `schedules/` | Validation, time-zone resolution (`timeutil.py`), state machine (`state.py`), edit/cancel/delete semantics |
| `worker/` | Claiming, leases, fencing, upload/processing/release/watch/disarm stages, retries, verify and cleanup jobs |
| `dashboard/` | Counts, activity feed, health/readiness (database, migrations, storage, worker heartbeat) |

### Frontend (`frontend/`)

Next.js 16 App Router. All pages are client components that call the API through the same-origin rewrite, so
cookies stay first-party and no secret reaches the browser bundle. `lib/api.ts` adds the CSRF header and retries
once on an expired token; `lib/hooks.ts` polls only while something is changing and the tab is visible;
`lib/upload.ts` uploads straight to storage with progress.

## Data model

```mermaid
erDiagram
  users ||--o{ sessions : has
  users ||--o{ projects : owns
  users ||--o{ youtube_connections : connects
  users ||--o{ oauth_states : starts
  projects ||--o{ media_assets : contains
  media_assets ||--o| upload_intents : reserved_by
  projects ||--o{ schedules : publishes
  media_assets ||--o{ schedules : "video / thumbnail"
  youtube_connections ||--o{ schedules : "uploads to"
  schedules ||--|| publish_jobs : "one publish job"
  media_assets ||--o{ publish_jobs : "verify_media"
  publish_jobs ||--o{ publish_attempts : records
  users ||--o{ activity_events : sees
```

Column-level details: [DATA_DICTIONARY.md](DATA_DICTIONARY.md).

## Sequence: connect a channel (live mode)

```mermaid
sequenceDiagram
  actor U as User
  participant W as Web (Next.js)
  participant A as API
  participant G as Google
  U->>W: Connect a channel
  W->>A: POST /channels/youtube/connect (cookie + CSRF)
  A->>A: state = random; store SHA-256(state), PKCE verifier (encrypted), session id, 10-min TTL
  A-->>W: authorization_url (scope youtube.force-ssl, access_type=offline, prompt=consent, PKCE S256)
  W->>G: browser redirect to consent screen
  G-->>A: GET /channels/youtube/callback?state&code (via the web origin)
  A->>A: state must exist, be unused, unexpired and belong to this session
  A->>G: exchange code + verifier for tokens
  A->>G: channels.list(mine=true)
  A->>A: encrypt refresh token (Fernet); upsert connection; on reconnect the channel must match
  A-->>U: 303 to /channels?result=connected
```

## Sequence: scheduled upload with the browser closed

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as API
  participant D as PostgreSQL
  participant K as Worker
  participant Y as YouTube
  participant S as R2
  B->>A: POST /schedules (Idempotency-Key, metadata, local time + zone, confirmations)
  A->>D: schedule (scheduled) + publish job (queued, run_after = upload time)
  Note over B: the user closes the browser
  loop every P4_WORKER_POLL_SECONDS
    K->>D: claim due job FOR UPDATE SKIP LOCKED, lease + generation++, per-channel lock
  end
  K->>Y: start resumable session (privacyStatus=private, publishAt if native release)
  K->>D: save encrypted session URI before sending bytes
  loop 8 MiB chunks (multiples of 256 KiB)
    K->>S: ranged GET of the verified object
    K->>Y: PUT chunk → 308 + confirmed range, or video id
    K->>D: confirmed_offset (fenced by generation), renew lease
  end
  Note over K,Y: connection lost → query the session, resume from the confirmed range
  K->>Y: videos.list (processing status) until processed
  K->>Y: set target visibility (upload_at_time) or keep the native schedule (publish_at_time)
  K->>Y: read back privacy / publishAt
  K->>D: schedule completed / armed, label from the readback, activity events
  B->>A: later: GET /schedules/{id} → "Uploaded privately" + video id + link (live only)
```

## Schedule state machine

Every change goes through `schedules/state.py::transition`; an illegal move raises and is covered by an exhaustive
unit test. The diagram shows the main paths; the complete table is `ALLOWED` in that file (for example, most
active states can also move to `needs_reconnect`, `needs_review` or `cancel_requested`).

```mermaid
stateDiagram-v2
  [*] --> draft
  [*] --> scheduled: created + approved
  draft --> scheduled: approve
  scheduled --> uploading: worker claims at upload time
  uploading --> processing: video id received
  processing --> ready_remote: YouTube finished processing
  ready_remote --> completed: visibility applied and read back
  ready_remote --> armed: native publishAt set (publish_at_time)
  armed --> completed: YouTube released it (read back)
  uploading --> retry_wait: transient error / quota
  processing --> retry_wait
  retry_wait --> uploading: backoff elapsed (resume, never re-insert a known id)
  uploading --> needs_review: ambiguous final response
  scheduled --> needs_reconnect: token revoked / invalid_grant
  needs_reconnect --> scheduled: channel reconnected
  scheduled --> cancelled: cancel before upload
  armed --> cancel_requested: cancel after upload
  cancel_requested --> cancelled: remote disarm verified
  uploading --> failed: permanent error
  failed --> scheduled: retry / edit
  completed --> [*]
  cancelled --> [*]
```

User-facing labels come from the state **plus the last YouTube readback**: "Published" is shown only after a
public readback; otherwise "Uploaded privately", "Uploaded — unlisted" or "Release scheduled on YouTube".

## Worker guarantees

| Risk | Mechanism |
|---|---|
| Two workers take the same job | `FOR UPDATE OF j SKIP LOCKED` + lease token; a test runs two workers concurrently |
| Two uploads to one channel at once | `pg_try_advisory_xact_lock(4004, hashtext(channel))` + re-check + in-batch dedupe |
| A stale worker writes after losing its lease | `generation` fencing on every write → `LeaseLost` |
| Crash mid-upload | Encrypted session URI and confirmed offset persisted first; the next worker queries and resumes |
| Final response lost | `final_chunk_sent` + session query; if the session is gone → `needs_review` (no blind re-upload); the user can link the video by ID |
| Quota exhausted | Wait until 00:05 America/Los_Angeles (quota reset), keep stage |
| Late public job | Held as missed window after `P4_LATE_GRACE_MINUTES` instead of publishing late |
| Cancel while uploading | `cancel_requested`; the worker finishes the safe step, then disarms/cleans and verifies |
| Worker down | Health check and dashboard show "Worker not responding"; jobs wait in the queue and run on restart (demonstrated, see TEST_EVIDENCE) |
