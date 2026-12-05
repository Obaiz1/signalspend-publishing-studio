# Research, licence review and reuse decisions

Date: 2026-12-05. Facts marked **verified** were read on official pages on that date. Facts marked **snapshot**
come from the project brief and were **not** re-checked; check them again before relying on them for cost or
policy decisions.

## YouTube Data API v3 (verified 2026-12-05)

| Fact | Source | How the app uses it |
|---|---|---|
| Revision of **2026-11-02**: uploads from unverified API projects are no longer restricted to private viewing; an omitted `status.privacyStatus` now defaults to **public** | [Revision history](https://developers.google.com/youtube/v3/revision_history) | Every upload sets `privacyStatus` explicitly (private first); public needs an extra confirmation |
| `videos.insert` draws on a dedicated *Video Uploads* quota bucket: 1 unit per call, default 100 uploads per day and 100 per minute per project. The 2025-12-04 entry lowered the upload cost "from approximately 1600 units to approximately 100 units"; separate buckets from 2026-06-01 | Revision history; [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert) | Quota errors pause the job until 00:05 America/Los_Angeles; one upload per channel at a time |
| `videos.insert` scopes: `youtube`, `youtube.upload`, `youtubepartner`, `youtube.force-ssl`; files up to 256 GiB | videos.insert | App limit is 200 MiB per video (cost and storage guardrail) |
| `videos.update` scopes: `youtube`, `youtubepartner`, `youtube.force-ssl` — **not** `youtube.upload`. Omitted `snippet` fields are cleared; omitted `privacyStatus`, `selfDeclaredMadeForKids` and `containsSyntheticMedia` keep their values | [videos.update](https://developers.google.com/youtube/v3/docs/videos/update) | The app requests only `youtube.force-ssl`, and always sends the complete snippet on update |
| `status.publishAt` works only for private videos that were never published; `privacyStatus` must be `private`; a past time publishes immediately | videos.insert / [Videos resource](https://developers.google.com/youtube/v3/docs/videos) | `publish_at_time` strategy keeps the video private, rejects past times and needs a 30-minute lead |
| `status.containsSyntheticMedia` (added 2024-10-30) | Revision history | Required question in the schedule wizard |
| `thumbnails.set`: JPEG or PNG, max 50 MiB since 2026-09-14 (2 MiB for Movies) | [thumbnails.set](https://developers.google.com/youtube/v3/docs/thumbnails/set) | App limit is 2 MiB (works everywhere); a refused thumbnail leads to "accept default thumbnail" |

Resumable uploads follow the [resumable upload protocol guide](https://developers.google.com/youtube/data/guides/using_resumable_upload_protocol)
(status query with `Content-Range: bytes */total`, 308 with a `Range` header for confirmed bytes). That page was
used while writing the adapter but not re-read on 2026-12-05; the adapter is tested against a fake server
(`tests/test_google_adapter.py`), not against Google.

## Other provider facts

| Fact | Status | Use |
|---|---|---|
| Google OAuth apps in *Testing* status issue refresh tokens that expire after about 7 days for these scopes ([OAuth 2.0](https://developers.google.com/identity/protocols/oauth2), [web-server flow](https://developers.google.com/identity/protocols/oauth2/web-server)) | Snapshot | Reconnect guidance in the UI and DEPLOYMENT |
| Cloudflare R2 Standard free allowance: 10 GB-month storage, 1 M Class A and 10 M Class B operations per month, no egress fees; beyond that it is billed ([R2 pricing](https://developers.cloudflare.com/r2/pricing/)) | Snapshot | Cost notes in DEPLOYMENT; app-level 8 GiB guardrail |
| R2 presigned PUT/GET use the S3 API hostname, are bearer capabilities, and need an exact CORS rule; HTML-form POST uploads are not supported ([R2 presigned URLs](https://developers.cloudflare.com/r2/api/s3/presigned-urls/)) | Snapshot | Short-lived presigned PUT only, CORS allow-list in DEPLOYMENT |
| Vercel cron jobs have plan-dependent frequency and duration limits and are not an always-on worker ([Vercel cron usage](https://vercel.com/docs/schedules/cron-jobs/usage-and-pricing)) | Snapshot | The worker is a separate long-running process |
| `SELECT … FOR UPDATE SKIP LOCKED` for queue claiming ([PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html)) | Well known | Worker claim query |
| YouTube API Services Terms and Developer Policies ([policies](https://developers.google.com/youtube/terms/developer-policies), [terms](https://developers.google.com/youtube/terms/api-services-terms-of-service)) | Snapshot | Consent, user control, revocation and deletion described in SECURITY_PRIVACY |

## Reference repositories

Licence metadata was read from the GitHub API on 2026-12-05. These repositories were **not** cloned, run or
modified, and **no code was copied** from any of them. The ideas listed come from the project brief's README-level
review; Project 4's code was written from the official documentation above.

| Repository | Licence (GitHub API) | Idea taken | Not taken |
|---|---|---|---|
| [Kavya-kakkar/youtube-scheduler-api](https://github.com/Kavya-kakkar/youtube-scheduler-api) | None declared (all rights reserved) | A FastAPI scheduler with publishing status | Drive staging, SQLite, APScheduler in the web process, single-user tokens |
| [rgomezp/youtube-scheduler](https://github.com/rgomezp/youtube-scheduler) | None declared | Per-project channel isolation, file hashes, dry runs | CLI design, no database |
| [padderzahoor/youtube-shorts-scheduler](https://github.com/padderzahoor/youtube-shorts-scheduler) | None declared | Metadata validation and chunk progress | Desktop credential files |
| [gitroomhq/postiz-app](https://github.com/gitroomhq/postiz-app) | AGPL-3.0 | Calendar, media library and channel screens as UX inspiration | Any code (AGPL would bind this repo), multi-platform architecture |
| [mayankjangir99/yt-manager](https://github.com/mayankjangir99/yt-manager) | None declared | Separating the API client from connection management | Watchers and unrelated automation |
| [Obaiz1/pakistani-social-media-content-detective](https://github.com/Obaiz1/pakistani-social-media-content-detective) (Project 1, same owner) | None declared | Quota accounting, retries, separating synthetic from live data | Read-only API key flow (cannot upload), public snapshot data |
| [Obaiz1/pakistan-social-audience-intelligence-engine](https://github.com/Obaiz1/pakistan-social-audience-intelligence-engine) (Project 3, same owner) | None declared | Provenance labels, explicit test evidence, dark/light accessible UI | Models, datasets |
| `Obaiz1/signalspend-ai` (Project 2, this repo) | — | Stack families, token-based design, docs discipline (SOURCE_AUDIT) | Basic auth, snapshot storage, KPI/ML/Spark code |

## Main decisions (details in ADR.md)

1. A separate app in `project4/` with its own ports, dependencies and lock files (ADR-001).
2. PostgreSQL as the durable job queue, no Redis or Celery (ADR-002).
3. Two release strategies, because `publishAt` has strict rules (ADR-003).
4. Own session authentication instead of the existing Basic auth (ADR-004).
5. A demo mode with a simulated provider so the whole flow is testable without credentials (ADR-005).
6. Media bytes go browser → storage directly; the API never streams video (ADR-006).
