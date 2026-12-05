# API contract

Base path: `/api/publishing/v1`. The browser calls it through the web origin (`http://localhost:3004`, Next.js
rewrite), so the session cookie is first-party. The API also listens on `:8004` for scripts and health checks.
The live OpenAPI schema is at `http://localhost:8004/docs` while the API runs.

## Conventions

| Topic | Rule |
|---|---|
| Authentication | Opaque `p4_session` cookie (`HttpOnly; SameSite=Lax`; `Secure` when `P4_PUBLIC_ORIGIN` is HTTPS). 401 `unauthenticated` when missing or expired |
| CSRF | Every `POST`/`PATCH`/`PUT`/`DELETE` needs `X-CSRF-Token` (from `GET /auth/csrf`, `/auth/me`, or the register/login response) **and** an allowed `Origin` (or `Sec-Fetch-Site: same-origin`). 403 `csrf_failed` / `origin_refused` otherwise |
| Errors | `{"code": "...", "message": "human text", "field_errors": {"field": "reason"}, "request_id": "..."}`. Never a stack trace. Generic codes: 400 `bad_request`, 401 `unauthenticated`, 403 `forbidden`, 404 `not_found`, 409 `conflict`, 422 `validation_failed` (with `field_errors`), 429 `rate_limited`, 503 `integration_unavailable` |
| Ownership | Another user's IDs answer **404** (not 403), so IDs cannot be probed |
| Concurrency | `PATCH` on projects and schedules sends `version`; a stale version answers 409 `version_conflict` |
| Idempotency | `POST /schedules` needs `Idempotency-Key` (≤ 80 chars). Same key + same body → same schedule; same key + different body → 409 `idempotency_key_reused` |
| Rate limits | Shared by all API instances (PostgreSQL `rate_limit_hits`): registration `P4_REGISTER_PER_HOUR` (default 8/h per IP); login 30 per 5 min per IP and 8 per 5 min per IP + email; password change and account deletion 5 per 15 min per user. 429 `rate_limited` with `Retry-After`. Uploads are bounded by quotas instead (account bytes, photos per project, global storage guardrail) |
| Time | Request: `local_time` (`YYYY-MM-DDTHH:MM`, no offset) + IANA `timezone` (+ `fold` 0/1 for repeated times). Response: ISO-8601 UTC |

## Public and health

| Method | Path | Notes |
|---|---|---|
| GET | `/meta` | Mode, `simulated`, storage kind, limits, YouTube categories, photo angles, demo faults, `real_uploads_enabled` |
| GET | `/health/live` | `{"status":"ok"}` if the process is up |
| GET | `/health/ready` | Database, migration head, storage, mode, worker heartbeat (`online`/`stale`/`never_seen`); 503 if not ready |

## Auth (`/auth`)

| Method | Path | Body → result |
|---|---|---|
| GET | `/auth/csrf` | → `{csrf_token}` (anonymous token before sign-in, session-bound after) |
| POST | `/auth/register` | `{email, password (10–128), display_name, timezone}` → 201 `{user, csrf_token, mode}` + cookie; 409 `email_taken` |
| POST | `/auth/login` | `{email, password}` → `{user, csrf_token, mode}` + cookie. 401 `invalid_credentials` for both unknown email and wrong password |
| POST | `/auth/logout` | → 204, session revoked |
| GET | `/auth/me` | → `{user, csrf_token, mode}` |
| PATCH | `/auth/profile` | `{display_name?, timezone?}` |
| POST | `/auth/password` | `{current_password, new_password}` → 204; other sessions revoked |
| DELETE | `/auth/account` | `{password, confirm: "DELETE MY ACCOUNT"}` → 202; account disabled now, cleanup job queued |

## Projects (`/projects`)

| Method | Path | Notes |
|---|---|---|
| GET | `/projects?q=&cursor=&limit=` | Newest first, cursor pagination, counts of photos/videos/schedules |
| POST | `/projects` | `{name, brand, category, price_text, description, features[], target_audience, keywords[]}` → 201 |
| GET | `/projects/{id}` | `{project, images[], videos[], thumbnails[], schedules[]}` |
| PATCH | `/projects/{id}` | Any project field + `version` |
| DELETE | `/projects/{id}` | 409 `project_in_use` while something is scheduled or in progress |
| POST | `/projects/{id}/images/reorder` | `{order: [asset ids]}` |
| GET | `/projects/{id}/brief` | `{brief, image_count}` — the external video-generation brief |

## Media (`/media`)

| Method | Path | Notes |
|---|---|---|
| POST | `/media/uploads/init` | `{project_id, kind: image|video|thumbnail, filename, mime, size, angle?, label?}` → 201 `{asset, upload: {url, method, headers, part_size?}, expires_at}`. `part_size` appears only when the storage takes the file in parts (hosted demo, files above 4,000,000 bytes). Checks type, size and account quota (reserved atomically): `quota_exceeded`, `image_limit`, `storage_guardrail` |
| PUT | *(signed URL)* | Browser uploads the bytes directly: R2 presigned PUT (live) or `/media/blob/{token}` (demo). With `part_size`: one PUT per part to the same URL with `Content-Range: bytes start-end/total` (parts aligned to `part_size`, retries replace the part); 400 `bad_range` if a part does not fit the upload, 413 if a body exceeds its range |
| POST | `/media/uploads/{id}/complete` | Server HEADs the object, checks size (`upload_missing`, `size_mismatch`, `upload_expired`); images/thumbnails verified now (`ready`/`rejected`), videos → `verifying` (worker) |
| POST | `/media/uploads/{id}/abort` | Releases the reservation |
| GET | `/media?kind=&project_id=` | Library across projects |
| GET | `/media/usage` | Bytes used / limit, counts per kind |
| GET | `/media/{id}` | `{asset, project_name, schedules[]}` |
| PATCH | `/media/{id}` | `{angle?, label?}` |
| DELETE | `/media/{id}` | 409 `asset_in_use` if an active schedule uses it |
| GET | `/media/{id}/preview` | `{url, expires_at, mime}` — short-lived signed GET (supports HTTP Range for video). Hosted demo: a range response carries at most 4,000,000 bytes (players request the rest), and a whole-file GET of a larger file returns 416 `range_required` |

## Channels (`/channels`)

| Method | Path | Notes |
|---|---|---|
| GET | `/channels` | `{items: [{id, mode, channel_id, channel_title, channel_handle, scopes, status, counts…}]}` |
| POST | `/channels/youtube/connect` | → `{authorization_url}` (Google in live mode, the local SIMULATED consent page in demo mode) |
| POST | `/channels/{id}/reconnect` | Same, bound to that channel; a different channel is refused |
| GET | `/channels/youtube/callback?state&code` | OAuth redirect target → 303 to `/channels?result=…`: `connected`, `consent_denied`, `state_missing`, `state_invalid`, `state_replayed`, `state_expired`, `session_mismatch`, `provider_error`, `code_missing`, `exchange_failed`, `partial_scopes`, `channel_lookup_failed`, `no_channel`, `ambiguous_channel`, `wrong_channel`, `no_refresh_token` |
| POST | `/channels/{id}/verify` | Re-checks the token and the channel → `{ok, status, reason?}` |
| GET | `/channels/{id}/impact` | What disconnecting would do: `{local_only[], in_flight[], armed[], remote_private[]}` |
| DELETE | `/channels/{id}` | `{acknowledge_armed}` — cancels local-only schedules, revokes the token; 409 `uploads_in_flight` while uploading, `armed_releases` until armed native releases are acknowledged |

## Schedules (`/schedules`)

| Method | Path | Notes |
|---|---|---|
| GET | `/schedules?group=&project_id=&from=&to=&limit=` | `group`: `scheduled`, `pending`, `success`, `failed`, `cancelled`, `draft`, `all` (filtered before the limit) |
| POST | `/schedules` | Header `Idempotency-Key`. Body: `project_id, video_id, thumbnail_id?, connection_id, title, description, tags[], category_id, default_language?, made_for_kids, contains_synthetic_media, target_visibility, release_strategy, local_time, timezone, fold?, approve, confirm_rights, confirm_public, confirm_repeat, demo_fault?` → 201 schedule |
| GET | `/schedules/{id}` | Schedule with `status_label`, `status_tone`, `status_group`, `actions[]`, progress, observed YouTube state, `youtube_url` (live mode only, never in demo) |
| PATCH | `/schedules/{id}` | Changed fields + `version`. Before upload: edits locally. After upload: metadata/visibility edits are queued as a remote update |
| POST | `/schedules/{id}/approve` | `{version, confirm_rights, confirm_public}` |
| POST | `/schedules/{id}/cancel` | Before upload → `cancelled`. After upload/armed → `cancel_requested` (worker disarms and verifies) |
| DELETE | `/schedules/{id}` | Removes it from lists (soft delete). Never deletes a video on YouTube |
| POST | `/schedules/{id}/retry` | From `failed`/`needs_review`; an ambiguous upload needs `{confirm_new_upload: true}` |
| POST | `/schedules/{id}/accept-default-thumbnail` | When YouTube refused the custom thumbnail |
| POST | `/schedules/{id}/reconcile` | `{video_id}` — link a video found in YouTube Studio instead of uploading again |
| GET | `/schedules/{id}/events` | `{events[], attempts[]}` — timeline and worker attempts |

Schedule errors the UI maps to wizard steps: `validation_failed` with `field_errors` (for example
`local_time: "Too soon"` when less than 2 minutes ahead, `confirm_rights`, `confirm_public`), `time_in_past`,
`nonexistent_local_time` (DST gap), `ambiguous_local_time` (needs `fold`), `insufficient_lead` (native release needs
the lead time), `repeat_requires_confirmation` (same video already scheduled to the channel), `channel_not_active`,
`not_editable`, `remote_locked`, `job_running`, `version_conflict`, `confirm_new_upload_required`.

## Dashboard

| Method | Path | Notes |
|---|---|---|
| GET | `/dashboard` | Counts by group, success rate with explicit denominator, next 7 days, upcoming, recent results, channels, storage, worker status |
| GET | `/activity?limit=` | Recent activity events for the user |
