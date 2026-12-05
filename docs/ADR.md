# Architecture decision records

Each record states the context, the decision, the alternatives that were rejected and the consequences.
Status of all records: **accepted** (2026-12-05).

## ADR-001 — An isolated app inside the existing repository

**Context.** The assignment asks for a new platform in the SignalSpend repository. The existing app has a shared
public demo workspace, owner-only Basic auth in hosted mode, serverless snapshot storage with 4 MiB uploads, and
heavy analytics/ML dependencies. None of that is safe for multi-user video publishing.

**Decision.** Add `project4/` as a self-contained app with its own backend package (`publishing_studio`), frontend,
lock files, database, ports (3004/8004/5434), environment names (`P4_*`) and Compose project. Copy and adapt the
design language (tokens, shell, panels) with provenance instead of importing the old app. Change nothing outside
`project4/` except an optional README link.

**Rejected.** Adding routes to the existing FastAPI app (would inherit its auth model and serverless runtime);
a separate repository (the assignment names this repository).

**Consequences.** Some UI code is duplicated rather than shared. The old app's tests, deployment and routes are
unaffected, which is verified by `git diff` (see TEST_EVIDENCE). A unified deployment would need its own ADR.

## ADR-002 — PostgreSQL as the durable job queue

**Context.** Uploads must run at the scheduled time with the browser closed, survive restarts, never double-upload,
and be auditable. Serverless cron is not a durable always-on worker.

**Decision.** One `publish_jobs` row per schedule, claimed by a separate long-running worker process with
`SELECT … FOR UPDATE OF j SKIP LOCKED`, a lease token, a lease expiry and a monotonically increasing generation used
as a fencing token on every state write. Network calls happen outside the claiming transaction. Uploads on the
same channel are serialised with a transaction-scoped advisory lock plus a re-check. Every attempt is recorded in
`publish_attempts`; user-visible events in `activity_events`.

**Rejected.** Redis/Celery/RQ (another stateful service to run and back up, and the database is already the source
of truth); APScheduler in the API process (dies with the web server); Vercel cron (plan-limited, not durable).

**Consequences.** Throughput is bounded by one database, which is far beyond YouTube's per-project upload quota.
The worker must run somewhere always-on; a laptop that is switched off cannot upload (a native YouTube schedule
that is already armed still releases — see ADR-003).

## ADR-003 — Two release strategies; prefer YouTube's native schedule for public releases

**Context.** "Publish at 18:00" can mean upload at 18:00, or be public at 18:00. Uploads and processing take time,
and a missed public release is worse than an early private upload.

**Decision.** Each schedule chooses:
- **upload_at_time** — the worker uploads as *private* at the time, waits for processing, then applies the target
  visibility and reads it back. Used for private and unlisted, and allowed for public.
- **publish_at_time** — the worker uploads as *private* with `status.publishAt` about 30 minutes early
  (`P4_PUBLIC_STAGE_LEAD_MINUTES`) so that YouTube itself releases the video at the exact time, even if this app is
  offline. The app watches and reads back the result.

Uploads always send `privacyStatus=private` explicitly (YouTube now defaults omitted privacy to public). Past
`publishAt` values are rejected because YouTube would publish immediately. A public job that is too late
(`P4_LATE_GRACE_MINUTES`) is held as *missed window* instead of being published late.

**Consequences.** Cancelling an armed native schedule requires a remote update (disarm) that is verified by readback;
the UI warns before disconnecting a channel with armed videos.

## ADR-004 — Own session authentication, not the old Basic auth or a third-party IdP

**Context.** Users need separate accounts and private data; the old proxy's Basic auth is a single owner password.

**Decision.** Email + password with Argon2id (with a dummy hash to equalise timing), opaque random session tokens
stored only as SHA-256 hashes, `HttpOnly; SameSite=Lax` cookies, CSRF tokens bound to the session by HMAC (plus a
signed double-submit token before sign-in), and Origin/Sec-Fetch-Site checks on every mutating request. The browser
talks to the API through a same-origin Next.js rewrite, so cookies are first-party.

Google OAuth is used only to *authorise YouTube access* for a channel, never to log in. Refresh tokens are encrypted
with Fernet (`MultiFernet` for rotation) and refreshed under a per-connection row lock.

**Rejected.** "Sign in with Google" as the account system (couples identity to one channel owner and complicates
multiple channels); JWTs in local storage (no revocation, XSS exposure).

## ADR-005 — Demo mode is a first-class, clearly labelled mode

**Context.** The app must be fully demonstrable without keys, and a demo must never be mistaken for a real upload.

**Decision.** `P4_MODE=demo` wires a simulated YouTube provider (persisted in the database so the API and worker
agree; with injectable faults) and local HMAC-signed blob storage. Demo mode cannot contact Google or R2, refuses
`P4_ALLOW_REAL_UPLOADS=true`, uses `SIM-` IDs and never renders youtube.com links. Live mode fails closed on missing
or unsafe configuration (demo DB password, missing keys, non-HTTPS public origin except localhost).

## ADR-006 — Media goes straight from the browser to private storage

**Decision.** The API issues short-lived presigned PUT URLs for a staging key; the browser uploads directly (R2 in
live mode, the local signed endpoint in demo mode). On `complete`, the server checks size with HEAD, verifies the
content (images synchronously with Pillow; videos in the worker with an ISO-BMFF parser) and copies it to an
immutable final key. Previews use short-lived presigned GET URLs. No video passes through the Next.js server.
