"""Durable DB-backed worker.

* Claim: short transaction, ``SELECT ... FOR UPDATE SKIP LOCKED``, new lease token + fencing generation.
* Network calls happen outside transactions. Every state write re-checks the lease token/generation
  (``fenced``), so a worker whose lease expired can never overwrite a newer owner's progress.
* The resumable session URI is persisted (encrypted) BEFORE any media byte is sent; the confirmed offset
  is the server-confirmed one, not bytes merely sent; the YouTube video ID is persisted the moment it is
  known and a schedule with a known ID never goes back to an insert.
"""

from __future__ import annotations

import logging
import random
import socket
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from .. import __version__, activity
from ..context import AppContext
from ..db import session_scope
from ..media import service as media
from ..media.storage import StorageError
from ..models import (
    MediaAsset,
    OAuthState,
    PublishAttempt,
    PublishJob,
    RateLimitHit,
    Schedule,
    UploadIntent,
    User,
    UserSession,
    WorkerHeartbeat,
    YouTubeConnection,
)
from ..schedules import state as S
from ..schedules.timeutil import local_text
from ..security import redact
from ..youtube.provider import ProviderError, RemoteVideo, UploadInterrupted, UploadMetadata
from ..youtube.service import ReconnectRequired, access_token, erase_tokens

log = logging.getLogger("publishing_studio.worker")

RUNNING_STATE = {"upload": S.UPLOADING, "processing": S.PROCESSING, "finalize": S.PROCESSING,
                 "release": S.READY_REMOTE, "watch": S.ARMED, "update_remote": S.ARMED}


class LeaseLost(Exception):
    """Another worker now owns this job; abandon without writing."""


class StopRequested(Exception):
    """Graceful shutdown between upload chunks."""


@dataclass
class Claim:
    job_id: uuid.UUID
    token: uuid.UUID
    generation: int
    job_type: str
    stage: str
    attempt_id: uuid.UUID
    recovered: bool


class Worker:
    def __init__(self, ctx: AppContext, worker_id: str | None = None):
        self.ctx = ctx
        self.s = ctx.settings
        self.worker_id = worker_id or f"{socket.gethostname()[:40]}-{uuid.uuid4().hex[:6]}"
        self.stopping = False
        self.processed = 0
        self.started_at = ctx.clock.now()

    @property
    def now(self) -> datetime:
        return self.ctx.clock.now()

    # ------------------------------------------------------------------------------- heartbeat
    def heartbeat(self, *, stopped: bool = False) -> None:
        with session_scope(self.ctx.factory) as db:
            hb = db.get(WorkerHeartbeat, self.worker_id)
            if hb is None:
                hb = WorkerHeartbeat(worker_id=self.worker_id, started_at=self.started_at, version=__version__,
                                     mode=self.s.mode, jobs_processed=0)
                db.add(hb)
            hb.last_seen_at = self.now
            hb.jobs_processed = self.processed
            hb.stopped_at = self.now if stopped else None

    # ----------------------------------------------------------------------------------- claim
    def claim(self, limit: int = 1) -> list[Claim]:
        """Claim due jobs. Row locks (SKIP LOCKED) stop two workers taking the same job; uploads are further
        serialised per channel with a transaction-scoped advisory lock plus a re-check of committed state, so
        neither a single batch nor two racing workers can start two uploads to one channel at once."""
        now = self.now
        claims: list[Claim] = []
        with session_scope(self.ctx.factory) as db:
            rows = db.execute(text("""
                SELECT j.id, j.stage, s.connection_id FROM publish_jobs j
                LEFT JOIN schedules s ON s.id = j.schedule_id
                WHERE ((j.state = 'queued' AND j.run_after <= :now)
                       OR (j.state = 'running' AND j.lease_until < :now))
                  AND NOT (j.stage = 'upload' AND s.id IS NOT NULL AND EXISTS (
                        SELECT 1 FROM publish_jobs j2 JOIN schedules s2 ON s2.id = j2.schedule_id
                        WHERE s2.connection_id = s.connection_id AND j2.id <> j.id AND j2.stage = 'upload'
                          AND j2.state = 'running' AND j2.lease_until >= :now))
                ORDER BY j.run_after
                LIMIT :fetch
                FOR UPDATE OF j SKIP LOCKED
            """), {"now": now, "fetch": max(limit * 4, limit + 4)}).all()
            ids: list[uuid.UUID] = []
            batch_channels: set[uuid.UUID] = set()
            for job_id, stage, connection_id in rows:
                if len(ids) >= limit:
                    break
                if stage == "upload" and connection_id is not None:
                    if connection_id in batch_channels or not self._channel_free(db, connection_id, job_id, now):
                        continue
                    batch_channels.add(connection_id)
                ids.append(job_id)
            for job_id in ids:
                job = db.get(PublishJob, job_id)
                recovered = job.state == "running"
                job.state = "running"
                job.lease_token = uuid.uuid4()
                job.generation += 1
                job.lease_until = now + timedelta(seconds=self.s.worker_lease_seconds)
                job.worker_id = self.worker_id
                job.attempts += 1
                job.updated_at = now
                attempt = PublishAttempt(job_id=job.id, stage=job.stage, worker_id=self.worker_id, started_at=now,
                                         reason="lease recovered after expiry" if recovered else None)
                db.add(attempt)
                db.flush()
                claims.append(Claim(job.id, job.lease_token, job.generation, job.job_type, job.stage, attempt.id,
                                    recovered))
        return claims

    @staticmethod
    def _channel_free(db: Session, connection_id: uuid.UUID, job_id: uuid.UUID, now: datetime) -> bool:
        got = db.execute(text("SELECT pg_try_advisory_xact_lock(4004, hashtext(:cid))"),
                         {"cid": str(connection_id)}).scalar()
        if not got:  # another worker is deciding for this channel right now
            return False
        busy = db.execute(text("""
            SELECT 1 FROM publish_jobs j2 JOIN schedules s2 ON s2.id = j2.schedule_id
            WHERE s2.connection_id = :cid AND j2.id <> :jid AND j2.stage = 'upload'
              AND j2.state = 'running' AND j2.lease_until >= :now
            LIMIT 1
        """), {"cid": connection_id, "jid": job_id, "now": now}).first()
        return busy is None

    @contextmanager
    def fenced(self, claim: Claim) -> Iterator[tuple[Session, PublishJob, Schedule | None]]:
        with session_scope(self.ctx.factory) as db:
            job = db.scalar(select(PublishJob).where(PublishJob.id == claim.job_id).with_for_update())
            if (job is None or job.state != "running" or job.lease_token != claim.token
                    or job.generation != claim.generation):
                raise LeaseLost(str(claim.job_id))
            sched = db.get(Schedule, job.schedule_id, with_for_update=True) if job.schedule_id else None
            job.lease_until = self.now + timedelta(seconds=self.s.worker_lease_seconds)
            job.updated_at = self.now
            yield db, job, sched

    # --------------------------------------------------------------------------- job outcomes
    def _end_attempt(self, db: Session, claim: Claim, outcome: str, code: str | None = None,
                     reason: str | None = None, http_status: int | None = None, confirmed: int | None = None):
        attempt = db.get(PublishAttempt, claim.attempt_id)
        if attempt and attempt.ended_at is None:
            attempt.ended_at = self.now
            attempt.outcome = outcome
            attempt.reason_code = code
            attempt.reason = redact(reason)[:400] if reason else attempt.reason
            attempt.http_status = http_status
            attempt.bytes_confirmed = confirmed

    @staticmethod
    def _release(job: PublishJob) -> None:
        job.lease_token = None
        job.lease_until = None
        job.worker_id = None

    def _event(self, db: Session, sched: Schedule, event_type: str, **details) -> None:
        activity.record(db, user_id=sched.user_id, resource_type="schedule", resource_id=sched.id,
                        event_type=event_type, at=self.now, title=sched.title, **details)

    def _enter(self, sched: Schedule, stage: str) -> None:
        target = RUNNING_STATE.get(stage)
        if target and sched.state != target and S.can_transition(sched.state, target):
            S.transition(sched, target)

    def _advance(self, db, claim, job, sched, stage: str, *, delay: float = 0, outcome: str = "ok",
                 reason: str | None = None) -> None:
        job.stage = stage
        job.state = "queued"
        job.run_after = self.now + timedelta(seconds=delay)
        if stage != claim.stage:
            job.stage_attempts = 0
        self._release(job)
        if sched is not None:
            sched.current_stage = stage
            sched.updated_at = self.now
            sched.version += 1
        self._end_attempt(db, claim, outcome, reason=reason, confirmed=job.confirmed_offset or None)

    def _complete(self, db, claim, job, sched: Schedule, remote: RemoteVideo | None) -> None:
        if remote is not None:
            self._observe(sched, remote)
        S.transition(sched, S.COMPLETED)
        sched.completed_at = self.now
        if sched.observed_privacy in ("public", "unlisted"):
            sched.verified_visible_at = sched.verified_visible_at or self.now
        sched.current_stage = "done"
        sched.review_reason = None
        sched.last_error_code = None
        sched.version += 1
        job.state = "succeeded"
        job.stage = "done"
        job.finished_at = self.now
        self._release(job)
        self._end_attempt(db, claim, "ok")
        self._event(db, sched, "schedule.completed", status=S.display(sched).label,
                    observed_privacy=sched.observed_privacy, video_id=sched.provider_video_id)

    def _review(self, db, claim, job, sched: Schedule, reason: str, detail: str | None = None) -> None:
        if sched.state != S.NEEDS_REVIEW:
            S.transition(sched, S.NEEDS_REVIEW)
        sched.review_reason = reason
        sched.last_error_code = reason
        sched.last_error_message = (detail or S.REVIEW_REASONS.get(reason, ""))[:400]
        sched.version += 1
        job.state = "blocked"
        job.run_after = self.now
        self._release(job)
        self._end_attempt(db, claim, "review", reason, detail)
        self._event(db, sched, "schedule.needs_review", reason=reason)

    def _fail(self, db, claim, job, sched: Schedule, code: str, message: str, http_status: int | None = None) -> None:
        S.transition(sched, S.FAILED)
        sched.last_error_code = code
        sched.last_error_message = message[:400]
        sched.version += 1
        job.state = "failed"
        job.last_error_code = code
        job.finished_at = self.now
        self._release(job)
        self._end_attempt(db, claim, "failed", code, message, http_status)
        self._event(db, sched, "schedule.failed", code=code, message=message)

    def _cancelled(self, db, claim, job, sched: Schedule, note: str) -> None:
        if sched.state != S.CANCEL_REQUESTED and S.can_transition(sched.state, S.CANCEL_REQUESTED):
            S.transition(sched, S.CANCEL_REQUESTED)
        S.transition(sched, S.CANCELLED)
        sched.cancelled_at = self.now
        sched.current_stage = "done"
        sched.last_error_message = note
        sched.version += 1
        job.state = "cancelled"
        job.finished_at = self.now
        self._release(job)
        self._end_attempt(db, claim, "ok", "cancelled", note)
        self._event(db, sched, "schedule.cancelled", note=note)

    def _needs_reconnect(self, claim: Claim, code: str) -> None:
        with self.fenced(claim) as (db, job, sched):
            if sched is None:
                return
            if sched.state != S.NEEDS_RECONNECT:
                S.transition(sched, S.NEEDS_RECONNECT)
            sched.last_error_code = code
            sched.last_error_message = "The YouTube authorization expired or was revoked. Reconnect the channel; " \
                                       "queued work resumes automatically."
            sched.version += 1
            job.state = "blocked"
            self._release(job)
            self._end_attempt(db, claim, "blocked", code)
            self._event(db, sched, "schedule.needs_reconnect", code=code)

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        base = self.s.retry_base_seconds * (2 ** min(attempt, 6))
        delay = min(1800.0, base) * (0.5 + random.random())
        return max(delay, retry_after or 0.0)

    def _quota_reset_delay(self) -> float:
        pacific = ZoneInfo("America/Los_Angeles")
        local = self.now.astimezone(pacific)
        reset = (local + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        return max(60.0, (reset - local).total_seconds())

    def _retry(self, claim: Claim, err: ProviderError | Exception, *, code: str, http_status: int | None = None,
               retry_after: float | None = None, quota: bool = False) -> None:
        with self.fenced(claim) as (db, job, sched):
            attempts = job.stage_attempts + (0 if quota else 1)
            message = getattr(err, "message", None) or "Temporary problem; will retry."
            if attempts >= self.s.max_stage_attempts and not quota:
                if sched is None:
                    job.state = "failed"
                    job.finished_at = self.now
                    self._release(job)
                    self._end_attempt(db, claim, "failed", code, message, http_status)
                    return
                if sched.provider_video_id:
                    self._review(db, claim, job, sched, "remote_divergence",
                                 f"Gave up after {attempts} attempts ({code}). The video exists on YouTube; retry "
                                 "when the problem is fixed.")
                else:
                    self._fail(db, claim, job, sched, code, f"Gave up after {attempts} attempts: {message}",
                               http_status)
                return
            delay = self._quota_reset_delay() if quota else self._backoff(attempts, retry_after)
            job.stage_attempts = attempts
            job.state = "queued"
            job.run_after = self.now + timedelta(seconds=delay)
            job.last_error_code = code
            self._release(job)
            self._end_attempt(db, claim, "retry", code, message, http_status, job.confirmed_offset or None)
            if sched is not None:
                if sched.state != S.RETRY_WAIT and S.can_transition(sched.state, S.RETRY_WAIT):
                    S.transition(sched, S.RETRY_WAIT)
                sched.last_error_code = code
                sched.last_error_message = (
                    "YouTube upload quota is exhausted; waiting for the daily reset." if quota else message)[:400]
                sched.version += 1
                self._event(db, sched, "schedule.retry_scheduled", code=code, in_seconds=int(delay))

    # ------------------------------------------------------------------------------- dispatch
    def run_once(self, limit: int = 1) -> int:
        """Claim and run due jobs. Returns the number processed."""
        claims = self.claim(limit)
        for claim in claims:
            self.run_claim(claim)
            self.processed += 1
        return len(claims)

    def run_claim(self, claim: Claim) -> None:
        try:
            if claim.job_type == "publish":
                handler = getattr(self, f"stage_{claim.stage}", None)
                if handler is None:
                    raise RuntimeError(f"unknown stage {claim.stage}")
                handler(claim)
            elif claim.job_type == "verify_media":
                self.verify_media(claim)
            elif claim.job_type == "storage_cleanup":
                self.storage_cleanup(claim)
            elif claim.job_type == "account_cleanup":
                self.account_cleanup(claim)
        except LeaseLost:
            log.warning("lease lost job=%s; abandoning without writes", claim.job_id)
        except StopRequested:
            self._yield_job(claim)
        except ReconnectRequired as exc:
            self._needs_reconnect(claim, exc.code)
        except ProviderError as exc:
            self._provider_error(claim, exc)
        except StorageError as exc:
            self._retry(claim, exc, code="storage_unavailable")
        except Exception as exc:  # noqa: BLE001 - unexpected bugs must not kill the worker
            log.exception("job=%s stage=%s failed unexpectedly", claim.job_id, claim.stage)
            try:
                self._retry(claim, exc, code=f"internal_{type(exc).__name__}"[:60])
            except LeaseLost:
                pass

    def _yield_job(self, claim: Claim) -> None:
        try:
            with self.fenced(claim) as (db, job, _sched):
                job.state = "queued"
                job.run_after = self.now
                self._release(job)
                self._end_attempt(db, claim, "superseded", "worker_shutdown", "Worker stopped; job released.")
        except LeaseLost:
            pass

    def _provider_error(self, claim: Claim, exc: ProviderError) -> None:
        if exc.kind == "transient":
            self._retry(claim, exc, code=exc.code, http_status=exc.http_status, retry_after=exc.retry_after)
            return
        if exc.kind == "quota":
            self._retry(claim, exc, code=exc.code, http_status=exc.http_status, quota=True)
            return
        if exc.kind == "auth":
            with session_scope(self.ctx.factory) as db:
                job = db.get(PublishJob, claim.job_id)
                sched = db.get(Schedule, job.schedule_id) if job and job.schedule_id else None
                if sched:
                    conn = db.get(YouTubeConnection, sched.connection_id, with_for_update=True)
                    if conn and conn.status == "active":
                        conn.status = "reconnect_required"
                        conn.last_error_code = exc.code
            self._needs_reconnect(claim, exc.code)
            return
        with self.fenced(claim) as (db, job, sched):
            if sched is None:
                job.state = "failed"
                self._release(job)
                self._end_attempt(db, claim, "failed", exc.code, exc.message, exc.http_status)
                return
            if sched.provider_video_id is None and claim.stage == "upload":
                self._fail(db, claim, job, sched, exc.code, exc.message, exc.http_status)
            elif exc.kind == "not_found":
                self._review(db, claim, job, sched, "remote_missing")
            else:
                self._review(db, claim, job, sched, "remote_divergence",
                             f"YouTube refused the {claim.stage} step ({exc.code}).")

    # ---------------------------------------------------------------------------- helpers
    @staticmethod
    def _observe(sched: Schedule, remote: RemoteVideo) -> None:
        sched.observed_privacy = remote.privacy_status
        sched.observed_publish_at = remote.publish_at
        sched.observed_upload_status = remote.upload_status
        sched.observed_processing_status = remote.processing_status

    def _observe_now(self, sched: Schedule, remote: RemoteVideo) -> None:
        self._observe(sched, remote)
        sched.observed_at = self.now

    def _cancel_point(self, db, claim, job, sched: Schedule) -> bool:
        """Honour a cancellation request at a safe point. Returns True if the job step must stop."""
        if sched.state != S.CANCEL_REQUESTED:
            return False
        armed = sched.observed_publish_at is not None or sched.remote_scheduled_at is not None
        if armed and sched.provider_video_id:
            self._advance(db, claim, job, sched, "disarm", reason="cancel requested: disarming release")
            return True
        note = ("Cancelled during upload; the unfinished upload session was abandoned, so no video was created."
                if not sched.provider_video_id else
                "Cancelled. The uploaded video stays private on YouTube (no release was scheduled). Delete it in "
                "YouTube Studio if you no longer need it.")
        self._cancelled(db, claim, job, sched, note)
        return True

    def _metadata(self, sched: Schedule) -> UploadMetadata:
        return UploadMetadata(
            title=sched.title, description=sched.description, tags=list(sched.tags or []),
            category_id=sched.category_id, default_language=sched.default_language,
            made_for_kids=sched.made_for_kids, contains_synthetic_media=sched.contains_synthetic_media,
            privacy_status="private", demo_fault=sched.demo_fault if self.s.is_demo else None,
            fault_key=sched.id.hex if self.s.is_demo else None,
        )

    # ------------------------------------------------------------------------- stage: upload
    def stage_upload(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
            if sched.provider_video_id:  # never re-insert once an ID is known
                self._advance(db, claim, job, sched, "processing")
                return
            conn = db.get(YouTubeConnection, sched.connection_id)
            if conn is None or conn.status != "active":
                raise ReconnectRequired(sched.connection_id)
            late_ok = bool((job.payload or {}).get("late_ok"))
            now = self.now
            if sched.target_visibility == "public" and not late_ok:
                if sched.release_strategy == "publish_at_time" and now >= sched.scheduled_at_utc:
                    self._review(db, claim, job, sched, "missed_window")
                    return
                if sched.release_strategy == "upload_at_time" and \
                        now > sched.scheduled_at_utc + timedelta(minutes=self.s.late_grace_minutes):
                    self._review(db, claim, job, sched, "missed_window")
                    return
            if not self.s.is_demo and not self.s.allow_real_uploads:
                self._review(db, claim, job, sched, "real_uploads_disabled")
                return
            asset = db.get(MediaAsset, sched.video_id)
            if asset is None or asset.state != "ready" or not asset.storage_key:
                self._fail(db, claim, job, sched, "video_unavailable", "The video file is no longer available.")
                return
            self._enter(sched, "upload")
            sched.upload_started_at = sched.upload_started_at or now
            if claim.recovered or (job.stage_attempts == 0 and not job.resumable_uri_enc):
                self._event(db, sched, "schedule.upload_started", recovered=claim.recovered or None)
            session = self.ctx.vault.decrypt(job.resumable_uri_enc) if job.resumable_uri_enc else None
            final_sent = job.final_chunk_sent
            key, total, mime = asset.storage_key, int(asset.size_bytes), asset.mime or "video/mp4"
            meta = self._metadata(sched)
            conn_id = sched.connection_id

        token = access_token(self.ctx, conn_id)
        offset = 0
        if session:
            try:
                status = self.ctx.youtube.query_upload(token, session, total)
            except ProviderError as exc:
                if exc.kind != "session_gone":
                    raise
                if final_sent:
                    with self.fenced(claim) as (db, job, sched):
                        self._review(db, claim, job, sched, "ambiguous_upload")
                    return
                session = None  # the final bytes were never sent, so no video can exist: safe to restart
            else:
                if status.complete:
                    self._persist_video(claim, status.video_id)
                    return
                offset = status.confirmed
        if not session:
            session = self.ctx.youtube.start_upload(token, meta, total, mime)
            with self.fenced(claim) as (db, job, sched):
                job.resumable_uri_enc = self.ctx.vault.encrypt(session)  # persisted before any byte is sent
                job.resumable_total = total
                job.confirmed_offset = 0
                job.final_chunk_sent = False
            offset = 0

        chunk_size = self.s.upload_chunk_bytes
        while offset < total:
            if self.stopping:
                raise StopRequested()
            with self.fenced(claim) as (db, job, sched):
                if self._cancel_point(db, claim, job, sched):
                    return
            end = min(offset + chunk_size, total) - 1
            data = self.ctx.storage.read_range(key, offset, end)
            if len(data) != end - offset + 1:
                raise StorageError("short read from storage")
            final = end == total - 1
            if final:
                with self.fenced(claim) as (db, job, sched):
                    job.final_chunk_sent = True
            token = access_token(self.ctx, conn_id)
            try:
                status = self.ctx.youtube.upload_chunk(token, session, data, offset, total)
            except UploadInterrupted:
                try:
                    status = self.ctx.youtube.query_upload(token, session, total)
                except ProviderError as exc:
                    if exc.kind != "session_gone":
                        raise
                    with self.fenced(claim) as (db, job, sched):
                        if final:
                            self._review(db, claim, job, sched, "ambiguous_upload")
                            return
                        job.resumable_uri_enc = None
                        job.confirmed_offset = 0
                    raise ProviderError("transient", "session_restart", "Upload session expired; restarting.") \
                        from None
                with self.fenced(claim) as (db, job, sched):
                    self._event(db, sched, "schedule.upload_resumed", confirmed=status.confirmed)
            if status.complete:
                self._persist_video(claim, status.video_id)
                return
            with self.fenced(claim) as (db, job, sched):
                job.confirmed_offset = status.confirmed
                if final and status.confirmed < total:
                    job.final_chunk_sent = False  # the server did not get the whole file: no video exists
            offset = status.confirmed
        raise ProviderError("transient", "upload_incomplete", "The upload did not complete; resuming.")

    def _persist_video(self, claim: Claim, video_id: str | None) -> None:
        if not video_id:
            raise ProviderError("permanent", "no_video_id", "Upload finished without a video ID.")
        with self.fenced(claim) as (db, job, sched):
            sched.provider_video_id = video_id
            sched.uploaded_at = self.now
            job.resumable_uri_enc = None
            job.confirmed_offset = job.resumable_total or job.confirmed_offset
            self._event(db, sched, "schedule.uploaded", video_id=video_id, simulated=sched.mode == "demo" or None)
            if sched.state == S.CANCEL_REQUESTED:
                self._cancelled(db, claim, job, sched,
                                "Cancelled. The upload finished just before the cancellation took effect; the video "
                                "is private on YouTube and was never scheduled for release.")
                return
            self._enter(sched, "processing")
            self._advance(db, claim, job, sched, "processing", delay=min(5.0, self.s.processing_poll_seconds))

    # --------------------------------------------------------------------- stage: processing
    def stage_processing(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
            self._enter(sched, "processing")
            vid, conn_id, uploaded_at = sched.provider_video_id, sched.connection_id, sched.uploaded_at
        token = access_token(self.ctx, conn_id)
        remote = self.ctx.youtube.get_video(token, vid)
        with self.fenced(claim) as (db, job, sched):
            if remote is None:
                self._review(db, claim, job, sched, "remote_missing")
                return
            self._observe_now(sched, remote)
            if remote.failed:
                self._fail(db, claim, job, sched, "processing_failed",
                           f"YouTube could not process the video ({remote.failure_reason or remote.upload_status}).")
            elif remote.processed:
                self._event(db, sched, "schedule.processed")
                self._advance(db, claim, job, sched, "finalize")
            elif uploaded_at and self.now - uploaded_at > timedelta(minutes=self.s.processing_timeout_minutes):
                self._review(db, claim, job, sched, "processing_timeout")
            else:
                self._advance(db, claim, job, sched, "processing", delay=self.s.processing_poll_seconds,
                              reason="still processing")

    # ----------------------------------------------------------------------- stage: finalize
    def stage_finalize(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
            self._enter(sched, "finalize")
            thumb = None
            if sched.thumbnail_id and sched.thumbnail_status == "pending":
                asset = db.get(MediaAsset, sched.thumbnail_id)
                if asset is not None and asset.state == "ready" and asset.storage_key:
                    thumb = (asset.storage_key, int(asset.size_bytes), asset.mime)
            vid, conn_id, target = sched.provider_video_id, sched.connection_id, sched.target_visibility
        if thumb:
            data = self.ctx.storage.read_range(thumb[0], 0, thumb[1] - 1)
            token = access_token(self.ctx, conn_id)
            try:
                self.ctx.youtube.set_thumbnail(token, vid, data, thumb[2])
            except ProviderError as exc:
                if exc.retryable or exc.kind == "auth":
                    raise
                with self.fenced(claim) as (db, job, sched):
                    sched.thumbnail_status = "failed"
                    self._event(db, sched, "schedule.thumbnail_failed", code=exc.code)
                    if target != "private":
                        self._review(db, claim, job, sched, "thumbnail_failed",
                                     f"YouTube refused the custom thumbnail ({exc.code}). Release is on hold.")
                        return
                    sched.last_error_message = "Custom thumbnail refused; the private video uses YouTube's default."
            else:
                with self.fenced(claim) as (db, job, sched):
                    sched.thumbnail_status = "set"
                    self._event(db, sched, "schedule.thumbnail_set")
        with self.fenced(claim) as (db, job, sched):
            if S.can_transition(sched.state, S.READY_REMOTE) and sched.state != S.READY_REMOTE:
                S.transition(sched, S.READY_REMOTE)
            self._advance(db, claim, job, sched, "release")

    # ------------------------------------------------------------------------ stage: release
    def stage_release(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
            self._enter(sched, "release")
            vid, conn_id = sched.provider_video_id, sched.connection_id
            target, strategy, when = sched.target_visibility, sched.release_strategy, sched.scheduled_at_utc
        token = access_token(self.ctx, conn_id)
        remote = self.ctx.youtube.get_video(token, vid)
        if remote is None:
            with self.fenced(claim) as (db, job, sched):
                self._review(db, claim, job, sched, "remote_missing")
            return
        if target == "private" or strategy == "upload_at_time":
            if remote.privacy_status != target:
                with self.fenced(claim) as (db, job, sched):  # last safe point before going visible
                    if self._cancel_point(db, claim, job, sched):
                        return
                self.ctx.youtube.update_status(token, remote, privacy=target, publish_at=None)
            readback = self.ctx.youtube.get_video(token, vid)
            with self.fenced(claim) as (db, job, sched):
                if readback is not None and readback.privacy_status == target and readback.publish_at is None:
                    self._complete(db, claim, job, sched, readback)
                else:
                    if readback is not None:
                        self._observe_now(sched, readback)
                    self._review(db, claim, job, sched, "remote_divergence")
            return
        # publish_at_time: arm YouTube's native scheduled release (never with a past time).
        if when <= self.now + timedelta(seconds=60):
            with self.fenced(claim) as (db, job, sched):
                self._observe_now(sched, remote)
                self._review(db, claim, job, sched, "missed_publish_time")
            return
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
        self.ctx.youtube.update_status(token, remote, privacy="private", publish_at=when)
        readback = self.ctx.youtube.get_video(token, vid)
        with self.fenced(claim) as (db, job, sched):
            if readback is None:
                self._review(db, claim, job, sched, "remote_missing")
                return
            self._observe_now(sched, readback)
            ok = readback.privacy_status == "private" and readback.publish_at is not None and \
                abs((readback.publish_at - when).total_seconds()) <= 1
            if not ok:
                self._review(db, claim, job, sched, "update_unverified")
                return
            S.transition(sched, S.ARMED)
            sched.remote_scheduled_at = readback.publish_at
            self._event(db, sched, "schedule.armed", publish_at=when.isoformat())
            delay = max(0.0, (when - self.now).total_seconds()) + 60
            self._advance(db, claim, job, sched, "watch", delay=delay)

    # -------------------------------------------------------------------------- stage: watch
    def stage_watch(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
            if sched.pending_changes:
                self._advance(db, claim, job, sched, "update_remote")
                return
            self._enter(sched, "watch")
            vid, conn_id, when = sched.provider_video_id, sched.connection_id, sched.scheduled_at_utc
        token = access_token(self.ctx, conn_id)
        remote = self.ctx.youtube.get_video(token, vid)
        with self.fenced(claim) as (db, job, sched):
            if remote is None:
                self._review(db, claim, job, sched, "remote_missing")
                return
            self._observe_now(sched, remote)
            now = self.now
            if remote.privacy_status == "public":
                self._complete(db, claim, job, sched, remote)
            elif remote.publish_at is not None and remote.publish_at > now:
                if abs((remote.publish_at - when).total_seconds()) > 1:
                    self._review(db, claim, job, sched, "remote_divergence",
                                 "YouTube's scheduled release time differs from this schedule.")
                    return
                self._advance(db, claim, job, sched, "watch", delay=(remote.publish_at - now).total_seconds() + 60,
                              reason="armed; waiting for release time")
            elif now < when + timedelta(minutes=30):
                self._advance(db, claim, job, sched, "watch", delay=self.s.armed_poll_seconds,
                              reason="release time reached; waiting for YouTube to show it public")
            else:
                self._review(db, claim, job, sched, "remote_divergence")

    # ------------------------------------------------------------------------- stage: disarm
    def stage_disarm(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            vid, conn_id = sched.provider_video_id, sched.connection_id
        token = access_token(self.ctx, conn_id)
        remote = self.ctx.youtube.get_video(token, vid)
        if remote is None:
            with self.fenced(claim) as (db, job, sched):
                self._review(db, claim, job, sched, "cancel_unverified", "The video could not be found to cancel it.")
            return
        if remote.privacy_status == "public":
            with self.fenced(claim) as (db, job, sched):
                self._observe_now(sched, remote)
                self._review(db, claim, job, sched, "already_public")
            return
        self.ctx.youtube.update_status(token, remote, privacy="private", publish_at=None)
        readback = self.ctx.youtube.get_video(token, vid)
        with self.fenced(claim) as (db, job, sched):
            if readback is not None:
                self._observe_now(sched, readback)
            if readback is not None and readback.privacy_status == "private" and readback.publish_at is None:
                sched.remote_scheduled_at = None
                self._cancelled(db, claim, job, sched, "Native YouTube release disarmed and verified: the video is "
                                                       "private with no scheduled publish time.")
            else:
                self._review(db, claim, job, sched, "cancel_unverified")

    # ------------------------------------------------------------------ stage: update_remote
    def stage_update_remote(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, sched):
            if self._cancel_point(db, claim, job, sched):
                return
            pending = dict(sched.pending_changes or {})
            if not pending:
                self._advance(db, claim, job, sched, "watch")
                return
            self._enter(sched, "update_remote")
            meta = self._metadata(sched)
            for k in ("title", "description", "tags", "category_id", "default_language"):
                if k in pending:
                    setattr(meta, k, pending[k])
            vid, conn_id = sched.provider_video_id, sched.connection_id
        new_time = datetime.fromisoformat(pending["scheduled_at_utc"]) if "scheduled_at_utc" in pending else None
        token = access_token(self.ctx, conn_id)
        remote = self.ctx.youtube.get_video(token, vid)
        if remote is None:
            with self.fenced(claim) as (db, job, sched):
                self._review(db, claim, job, sched, "remote_missing")
            return
        if {"title", "description", "tags", "category_id", "default_language"} & set(pending):
            remote = self.ctx.youtube.update_snippet(token, remote, meta)
        if new_time is not None:
            if new_time <= self.now + timedelta(seconds=60):
                with self.fenced(claim) as (db, job, sched):
                    self._review(db, claim, job, sched, "missed_publish_time")
                return
            self.ctx.youtube.update_status(token, remote, privacy="private", publish_at=new_time)
        readback = self.ctx.youtube.get_video(token, vid)
        with self.fenced(claim) as (db, job, sched):
            if readback is None:
                self._review(db, claim, job, sched, "remote_missing")
                return
            self._observe_now(sched, readback)
            ok = True
            if "title" in pending and readback.title and readback.title != pending["title"]:
                ok = False
            if new_time is not None and (readback.publish_at is None or
                                         abs((readback.publish_at - new_time).total_seconds()) > 1):
                ok = False
            if not ok:
                self._review(db, claim, job, sched, "update_unverified")
                return
            for k in ("title", "description", "tags", "category_id", "default_language"):
                if k in pending:
                    setattr(sched, k, pending[k])
            if new_time is not None:
                sched.scheduled_at_utc = new_time
                sched.timezone = pending.get("timezone", sched.timezone)
                sched.local_time_text = local_text(new_time, sched.timezone)
                sched.remote_scheduled_at = readback.publish_at
            sched.pending_changes = None
            self._event(db, sched, "schedule.remote_change_applied", fields=sorted(pending))
            if sched.state != S.ARMED and S.can_transition(sched.state, S.ARMED):
                S.transition(sched, S.ARMED)
            delay = max(0.0, (sched.scheduled_at_utc - self.now).total_seconds()) + 60
            self._advance(db, claim, job, sched, "watch", delay=delay)

    # ---------------------------------------------------------------------- other job types
    def verify_media(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, _):
            asset = db.get(MediaAsset, job.asset_id, with_for_update=True)
            if asset is None or asset.state != "verifying":
                job.state = "succeeded"
                job.finished_at = self.now
                self._release(job)
                self._end_attempt(db, claim, "ok", "nothing_to_do")
                return
            media.verify_and_finalize(self.ctx, db, asset)
            job.state = "succeeded"
            job.finished_at = self.now
            self._release(job)
            self._end_attempt(db, claim, "ok" if asset.state == "ready" else "failed",
                              None if asset.state == "ready" else "rejected", asset.reject_reason)

    def storage_cleanup(self, claim: Claim) -> None:
        with self.fenced(claim) as (db, job, _):
            keys = list((job.payload or {}).get("keys", []))
        for key in keys:
            self.ctx.storage.delete(key)
        with self.fenced(claim) as (db, job, _):
            job.state = "succeeded"
            job.finished_at = self.now
            self._release(job)
            self._end_attempt(db, claim, "ok", confirmed=len(keys))

    def account_cleanup(self, claim: Claim) -> None:
        """Durable account deletion: wait for in-flight work, disarm native releases, cancel the rest,
        revoke Google access, purge storage, then delete all rows of the user."""
        with self.fenced(claim) as (db, job, _):
            user_id = job.user_id
            if user_id is None or db.get(User, user_id) is None:
                job.state = "succeeded"
                job.finished_at = self.now
                self._release(job)
                self._end_attempt(db, claim, "ok", "already_deleted")
                return
            waiting = False
            for pj in db.scalars(select(PublishJob).where(PublishJob.user_id == user_id,
                                                          PublishJob.job_type == "publish",
                                                          PublishJob.id != job.id).with_for_update()):
                sched = db.get(Schedule, pj.schedule_id, with_for_update=True)
                if sched is None or sched.state in S.TERMINAL or sched.state == S.FAILED:
                    continue
                if pj.state == "running" and pj.lease_until and pj.lease_until > self.now:
                    if sched.state != S.CANCEL_REQUESTED and S.can_transition(sched.state, S.CANCEL_REQUESTED):
                        S.transition(sched, S.CANCEL_REQUESTED)
                        sched.cancel_requested_at = self.now
                    waiting = True
                elif sched.state == S.ARMED or (sched.state == S.CANCEL_REQUESTED and pj.stage == "disarm"
                                                and pj.state == "queued"):
                    if sched.state == S.ARMED:
                        S.transition(sched, S.CANCEL_REQUESTED)
                        sched.cancel_requested_at = self.now
                        pj.stage, pj.state, pj.run_after = "disarm", "queued", self.now
                    waiting = True
                else:
                    if sched.state != S.CANCEL_REQUESTED and S.can_transition(sched.state, S.CANCEL_REQUESTED):
                        S.transition(sched, S.CANCEL_REQUESTED)
                    if S.can_transition(sched.state, S.CANCELLED):
                        S.transition(sched, S.CANCELLED)
                    sched.cancelled_at = self.now
                    pj.state = "cancelled"
            if waiting:
                self._advance(db, claim, job, None, job.stage, delay=10, reason="waiting for in-flight work")
                return
            for conn in db.scalars(select(YouTubeConnection).where(YouTubeConnection.user_id == user_id)):
                erase_tokens(self.ctx, conn, revoke=True)
                conn.status = "disconnected"
            keys = [k for row in db.execute(select(MediaAsset.storage_key, MediaAsset.staging_key).where(
                MediaAsset.user_id == user_id)) for k in row if k]
        for key in keys:
            self.ctx.storage.delete(key)
        with self.fenced(claim) as (db, job, _):
            db.execute(delete(PublishJob).where(PublishJob.user_id == user_id, PublishJob.id != job.id))
            db.execute(delete(User).where(User.id == user_id))
            job.user_id = None
            job.payload = {"deleted_objects": len(keys), "finished_at": self.now.isoformat()}
            job.state = "succeeded"
            job.finished_at = self.now
            self._release(job)
            self._end_attempt(db, claim, "ok", confirmed=len(keys))
        log.info("account cleanup finished objects=%d", len(keys))

    # --------------------------------------------------------------------------- maintenance
    def maintenance(self) -> dict[str, int]:
        now = self.now
        expired = 0
        with session_scope(self.ctx.factory) as db:
            for intent in db.scalars(select(UploadIntent).where(
                    UploadIntent.state == "open", UploadIntent.expires_at < now).with_for_update(skip_locked=True)
                    .limit(50)):
                asset = db.get(MediaAsset, intent.asset_id, with_for_update=True)
                intent.state = "expired"
                intent.completed_at = now
                if asset is not None and asset.state == "pending_upload":
                    asset.state = "rejected"
                    asset.reject_reason = "The upload window expired before the upload completed."
                    if asset.staging_key:
                        db.add(PublishJob(user_id=asset.user_id, job_type="storage_cleanup", stage="delete",
                                          state="queued", run_after=now, payload={"keys": [asset.staging_key]}))
                expired += 1
            db.execute(delete(OAuthState).where(OAuthState.expires_at < now - timedelta(days=1)))
            db.execute(delete(UserSession).where(UserSession.expires_at < now - timedelta(days=30)))
            db.execute(delete(RateLimitHit).where(RateLimitHit.at < now - timedelta(days=1)))
        return {"expired_intents": expired}
