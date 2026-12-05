# Data dictionary

PostgreSQL schema created by Alembic migrations `0001`–`0003` (`backend/migrations/versions/`). Generated from the live
`information_schema` of the migrated development database on 2026-12-05. All timestamps are `timestamptz` and
stored in UTC. All primary keys are UUIDs except where noted. Every user-owned table carries `user_id`, and every
query is scoped by it; composite unique keys `(id, user_id)` let foreign keys enforce same-owner references.

Secrets are never stored in clear text: session tokens and OAuth state are stored as SHA-256 hashes; OAuth tokens,
PKCE verifiers and resumable-upload URIs are Fernet-encrypted (`*_enc` columns).

## users
| Column | Type | Notes |
|---|---|---|
| id | uuid | PK |
| email | varchar(320) | As typed (for display) |
| normalized_email | varchar(320) | Lower-cased, unique — login key |
| password_hash | text | Argon2id (time cost 3, 64 MiB, parallelism 2) |
| display_name | varchar(80) | |
| timezone | varchar(64) | IANA zone, default `Asia/Karachi` |
| is_demo | boolean | Created by a demo seed |
| created_at / updated_at | timestamptz | |
| disabled_at | timestamptz? | Set when the account is deleted; blocks sign-in immediately |
| deletion_requested_at | timestamptz? | Cleanup job (revoke tokens, disarm, purge storage, delete rows) |

## sessions
| Column | Type | Notes |
|---|---|---|
| id | uuid | PK; also the CSRF binding input |
| token_hash | varchar(64) | SHA-256 of the cookie value, unique. The raw token exists only in the cookie |
| user_id | uuid | FK users |
| created_at, expires_at, last_seen_at | timestamptz | Default TTL 168 h (`P4_SESSION_TTL_HOURS`) |
| revoked_at | timestamptz? | Sign-out, password change, account deletion |

## projects
| Column | Type | Notes |
|---|---|---|
| id, user_id | uuid | PK; unique `(id, user_id)` |
| name | varchar(120) | Required, whitespace-normalised |
| brand, category, price_text | varchar(120/80/60) | Free text shown in the brief |
| description | text | ≤ 5000 chars |
| features, keywords | jsonb (string arrays) | ≤ 20 features, ≤ 30 keywords |
| target_audience | varchar(300) | |
| version | int | Optimistic concurrency for PATCH |
| created_at, updated_at, archived_at | timestamptz | |

## media_assets
| Column | Type | Notes |
|---|---|---|
| id, user_id, project_id | uuid | Unique `(id, user_id)` |
| kind | varchar(16) | `image`, `video`, `thumbnail` |
| angle | varchar(16)? | Images: `front`, `back`, `left`, `right`, `top`, `detail`, `in-use`, `other` |
| label, sort_order | varchar(120), int | Display label and photo order |
| original_filename | varchar(200) | Sanitised; never used as a storage path |
| declared_mime, declared_size | | What the browser claimed at `init` |
| mime, size_bytes, sha256 | | What the server measured after upload |
| width, height, duration_ms, video_codec, audio_codec | | From Pillow (images) or the ISO-BMFF parser (MP4) |
| staging_key → storage_key | varchar(400) | Upload goes to a staging key, verified content is copied to `users/{u}/projects/{p}/{asset}/original.{ext}` (unique) |
| state | varchar(20) | `pending_upload`, `verifying`, `ready`, `rejected`, `deleted` (check constraint) |
| reject_reason | varchar(300)? | Human-readable reason |
| is_sample | boolean | Generated demo asset |
| created_at, verified_at, deleted_at | timestamptz | |

## upload_intents
Reservations that make concurrent uploads respect the account quota.

| Column | Type | Notes |
|---|---|---|
| id, user_id, asset_id | uuid | `asset_id` unique |
| expected_size, expected_mime | | Must match on `complete` |
| staging_key | varchar(400) | |
| reserved_bytes | bigint | Counted against `P4_MAX_ACCOUNT_BYTES` while open |
| state | varchar(16) | `open`, `completed`, `aborted`, `expired` |
| created_at, expires_at, completed_at | timestamptz | Intent TTL 20 min |

## youtube_connections
| Column | Type | Notes |
|---|---|---|
| id, user_id | uuid | Unique `(user_id, channel_id)` |
| mode | varchar(8) | `demo` or `live` — a demo connection can never be used in live mode |
| channel_id, channel_title, channel_handle | | From `channels.list(mine=true)` at connect time |
| scopes | jsonb | Scopes actually granted |
| refresh_token_enc, access_token_enc | text? | Fernet ciphertext |
| access_expires_at | timestamptz? | |
| key_version | varchar(16) | Fingerprint of the encryption key (rotation) |
| status | varchar(24) | `active`, `reconnect_required`, `disconnected` (check constraint) |
| last_verified_at, last_error_code | | |
| version | int | Row version |
| created_at, updated_at, disconnected_at | timestamptz | |

## oauth_states
Single-use OAuth `state` values (10-minute TTL).

| Column | Type | Notes |
|---|---|---|
| state_hash | varchar(64) | SHA-256 of the state, unique |
| user_id, session_id | uuid | The callback must arrive in the same session |
| code_verifier_enc | text | PKCE verifier, encrypted |
| purpose | varchar(16) | `connect` or `reconnect` |
| connection_id | uuid? | For reconnect: the channel must match |
| created_at, expires_at, consumed_at | timestamptz | |

## schedules
One scheduled upload of one verified video to one channel.

| Column | Type | Notes |
|---|---|---|
| id, user_id, project_id, video_id, thumbnail_id?, connection_id | uuid | All same-owner |
| mode | varchar(8) | Copied from the connection |
| title (≤100), description, tags (jsonb), category_id, default_language | | YouTube metadata (validated: title ≤ 100, description ≤ 5000 bytes, tags ≤ 500 chars total, no `<` `>`) |
| made_for_kids, contains_synthetic_media | boolean | Required answers (YouTube/COPPA; altered-content disclosure) |
| target_visibility | varchar(10) | `private`, `unlisted`, `public` |
| release_strategy | varchar(20) | `upload_at_time`, `publish_at_time` |
| timezone, local_time_text | | What the user picked, e.g. `Asia/Karachi`, `2026-12-08T18:00` |
| scheduled_at_utc | timestamptz | Resolved instant (DST gap rejected, fold chosen explicitly) |
| upload_after_utc | timestamptz | When the worker may start (earlier for `publish_at_time`) |
| state, current_stage | varchar(24) | See the state machine in ARCHITECTURE.md |
| version | int | Optimistic concurrency for edits |
| idempotency_key | varchar(80) | Unique per user (`Idempotency-Key` header) |
| approved_at, repeat_confirmed | | Approval and "upload the same video again" confirmation |
| demo_fault | varchar(32)? | Demo mode only: injected provider fault |
| provider_video_id | varchar(64)? | Real YouTube ID (live) or `SIM-…` (demo) |
| observed_privacy, observed_publish_at, observed_upload_status, observed_processing_status, observed_at | | Last readback from YouTube — the basis of every status label |
| thumbnail_status | varchar(20) | `none`, `pending`, `set`, `rejected`, `default_accepted` |
| upload_started_at, uploaded_at, remote_scheduled_at, verified_visible_at, completed_at, cancel_requested_at, cancelled_at | timestamptz? | Milestones |
| pending_changes | jsonb? | Remote edits waiting to be applied by the worker |
| review_reason, last_error_code, last_error_message | | Why a schedule needs attention |
| created_at, updated_at, deleted_at | timestamptz | Delete is a soft delete (history kept for the user) |

## publish_jobs
The durable queue. Exactly one `publish` job per schedule (partial unique index), one active `verify_media` job per asset.

| Column | Type | Notes |
|---|---|---|
| id, user_id, schedule_id?, asset_id? | uuid | |
| job_type | varchar(24) | `publish`, `verify_media`, `account_cleanup`, `storage_cleanup` |
| stage | varchar(24) | publish: `upload`, `processing`, `finalize`, `release`, `watch`, `disarm`, `update_remote`, `done` (`schedules/state.py::STAGES` also reserves `verify_cancel`); verify_media: `verify`; storage_cleanup: `delete`; account_cleanup: `start` |
| state | varchar(16) | `queued`, `running`, `succeeded`, `failed`, `cancelled`, `blocked` (check constraint) |
| run_after | timestamptz | Next eligible time (indexed with state) |
| attempts, stage_attempts | int | Retry counters (backoff with jitter) |
| lease_until, lease_token, worker_id | | Claim lease; renewed while uploading |
| generation | int | Fencing token: every write checks it, so a stale worker cannot overwrite |
| resumable_uri_enc | text? | Encrypted YouTube resumable session URI, saved before any bytes are sent |
| resumable_total, confirmed_offset, final_chunk_sent | | Resume point; `final_chunk_sent` distinguishes "lost final response" from "not finished" |
| payload | jsonb? | Job-specific data |
| last_error_code | varchar(64)? | |
| created_at, updated_at, finished_at | timestamptz | |

## publish_attempts
One row per worker attempt (shown as "Worker attempts" in the UI): `job_id`, `stage`, `worker_id`, `started_at`,
`ended_at`, `outcome` (`ok`, `retry`, `failed`, `blocked`, `review`, `superseded`), `reason_code`, `reason`, `http_status`,
`bytes_confirmed`.

## activity_events
User-visible timeline: `user_id`, `resource_type` (`schedule`, `project`, `media`, `channel`, `account`),
`resource_id`, `event_type` (e.g. `schedule.upload_resumed`), `details` (jsonb, no secrets), `created_at`.

## worker_heartbeat
`worker_id` (PK, host + random suffix), `started_at`, `last_seen_at`, `version`, `mode`, `jobs_processed`,
`stopped_at`. The dashboard shows "Worker online / not responding / not started" from it.
On serverless hosting the bounded tick reports as `serverless-tick`.

## sim_remote_videos, sim_upload_sessions (demo mode only)
The simulated YouTube provider's state, stored in the database so the API and the worker see the same "remote"
videos across restarts. Text primary keys (`SIM-…`). Never populated in live mode.

## blob_objects, blob_parts (hosted demo only, migrations `0002`, `0003`)
Media bytes for the hosted demo (`P4_STORAGE_BACKEND=database`), which has no shared disk. Empty in local demo
mode (files on disk) and refused in live mode (Cloudflare R2). Objects are addressed by the same storage keys as
the other backends and reached only through short-lived signed URLs. Migration `0003` split the original
single-row objects into parts and dropped `blob_objects.data` and `size_bytes`.

`blob_objects`

| Column | Type | Notes |
|---|---|---|
| key | varchar(400) PK | `[staging/]users/{user}/projects/{project}/{asset}/{name}`, validated before every access |
| content_type | varchar(64) | Signed MIME type |
| created_at | timestamptz | |

`blob_parts` — the object's bytes in pieces of at most 4,000,000 bytes, so each upload request and each preview
response stays under the platform's 4.5 MB body limit. Deleted with the object (`ON DELETE CASCADE`).

| Column | Type | Notes |
|---|---|---|
| key | varchar(400) PK, FK → blob_objects | |
| offset_bytes | bigint PK | Multiple of 4,000,000 |
| size_bytes | int | ≤ 4,000,000; the object's size is the sum (an unfinished upload reports what has arrived) |
| data | bytea | `STORAGE EXTERNAL` (stored out of line, uncompressed) so range reads fetch only the requested bytes |

## rate_limit_hits (migration `0003`)
One row per counted attempt for the sliding-window rate limits, shared by all API instances: `id` (identity),
`key_hash` (SHA-256 hex of the limiter key, e.g. `login:<ip>:<email>` — the key itself is never stored), `at`
(timestamptz). Index `(key_hash, at)`. Rows older than the window are removed on the next attempt for that key, and
the worker deletes anything older than a day.
