"""Schedule creation/edit/cancel/delete/retry/reconcile under explicit state rules.

Lock order everywhere (API and worker): publish_jobs row first, then the schedules row. A job claimed by a
worker is ``running`` with a live lease; the API never edits a running job's stage, it raises a
cancellation flag the worker honours at its next safe point.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import activity
from ..context import AppContext
from ..errors import Conflict, Invalid, NotFound
from ..media.service import owned_asset, owned_project
from ..models import MediaAsset, PublishJob, Schedule, YouTubeConnection
from ..youtube.provider import ProviderError
from ..youtube.service import ReconnectRequired, access_token, owned_connection
from ..youtube.simulated import FAULTS
from . import state as S
from .timeutil import local_text, to_utc

CATEGORIES = {
    "1": "Film & Animation", "2": "Autos & Vehicles", "10": "Music", "15": "Pets & Animals", "17": "Sports",
    "19": "Travel & Events", "20": "Gaming", "22": "People & Blogs", "23": "Comedy", "24": "Entertainment",
    "25": "News & Politics", "26": "Howto & Style", "27": "Education", "28": "Science & Technology",
}
MIN_LEAD = timedelta(minutes=2)
MAX_AHEAD = timedelta(days=365)
LANG_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
NO_REMOTE_CANCELLABLE = {S.DRAFT, S.SCHEDULED, S.NEEDS_RECONNECT, S.NEEDS_REVIEW, S.FAILED, S.RETRY_WAIT}


# ------------------------------------------------------------------------------------ validation
def clean_metadata(data: dict[str, Any]) -> dict[str, Any]:
    errors: dict[str, str] = {}
    title = " ".join(str(data.get("title", "")).split())
    description = str(data.get("description", "")).replace("\r\n", "\n").strip()
    if not title:
        errors["title"] = "Enter a title"
    elif len(title) > 100:
        errors["title"] = "Titles are limited to 100 characters"
    if "<" in title or ">" in title:
        errors["title"] = "YouTube does not allow < or > in titles"
    if len(description.encode("utf8")) > 5000:
        errors["description"] = "Descriptions are limited to 5000 bytes"
    if "<" in description or ">" in description:
        errors["description"] = "YouTube does not allow < or > in descriptions"
    tags: list[str] = []
    for raw in data.get("tags") or []:
        tag = " ".join(str(raw).split()).strip(",")
        if tag and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag[:100])
    # YouTube counts quotes around tags containing spaces plus comma separators toward 500 characters.
    tag_chars = sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)
    if tag_chars > 500:
        errors["tags"] = "Tags are limited to 500 characters in total"
    if any("<" in t or ">" in t for t in tags):
        errors["tags"] = "Tags cannot contain < or >"
    category = str(data.get("category_id", "22"))
    if category not in CATEGORIES:
        errors["category_id"] = "Choose a listed category"
    language = data.get("default_language") or None
    if language and not LANG_RE.match(language):
        errors["default_language"] = "Use a language code such as en or ur"
    if errors:
        raise Invalid("Some publishing details need attention.", field_errors=errors)
    return {"title": title, "description": description, "tags": tags, "category_id": category,
            "default_language": language}


def compute_times(ctx: AppContext, *, local_time: str, tz: str, fold: int | None, strategy: str,
                  visibility: str, require_future: bool = True) -> tuple[datetime, datetime]:
    if strategy == "publish_at_time" and visibility != "public":
        raise Invalid("Native scheduled release is only for public videos.",
                      field_errors={"release_strategy": "Use 'upload at scheduled time' for private/unlisted"})
    scheduled = to_utc(local_time, tz, fold)
    now = ctx.clock.now()
    lead = timedelta(minutes=ctx.settings.public_stage_lead_minutes)
    if require_future:
        if scheduled <= now:
            raise Invalid("The scheduled time is in the past.", code="time_in_past",
                          field_errors={"local_time": "Choose a future date and time"})
        if scheduled < now + MIN_LEAD:
            raise Invalid("Schedule at least 2 minutes ahead.", field_errors={"local_time": "Too soon"})
        if scheduled > now + MAX_AHEAD:
            raise Invalid("Schedule within one year.", field_errors={"local_time": "Too far ahead"})
        if strategy == "publish_at_time" and scheduled < now + lead:
            raise Invalid(
                f"Native release needs at least {ctx.settings.public_stage_lead_minutes} minutes to upload and "
                "process first. Pick a later time or choose 'upload at scheduled time'.",
                code="insufficient_lead", field_errors={"local_time": "Not enough lead time"},
            )
    upload_after = scheduled - lead if strategy == "publish_at_time" else scheduled
    return scheduled, max(upload_after, now) if require_future else upload_after


def _check_assets(ctx: AppContext, db: Session, user_id: uuid.UUID, project_id: uuid.UUID, video_id: uuid.UUID,
                  thumbnail_id: uuid.UUID | None) -> tuple[MediaAsset, MediaAsset | None]:
    owned_project(db, user_id, project_id)
    video = owned_asset(db, user_id, video_id)
    errors: dict[str, str] = {}
    if video.kind != "video":
        errors["video_id"] = "Choose a video file"
    elif video.project_id != project_id:
        errors["video_id"] = "The video belongs to a different project"
    elif video.state != "ready":
        errors["video_id"] = "The video is not verified yet"
    thumb = None
    if thumbnail_id:
        thumb = owned_asset(db, user_id, thumbnail_id)
        if thumb.kind != "thumbnail":
            errors["thumbnail_id"] = "Choose a thumbnail image (JPEG/PNG)"
        elif thumb.project_id != project_id:
            errors["thumbnail_id"] = "The thumbnail belongs to a different project"
        elif thumb.state != "ready":
            errors["thumbnail_id"] = "The thumbnail is not verified yet"
    if errors:
        raise Invalid("Some publishing details need attention.", field_errors=errors)
    return video, thumb


def _check_connection(ctx: AppContext, db: Session, user_id: uuid.UUID, connection_id: uuid.UUID) -> YouTubeConnection:
    conn = owned_connection(db, user_id, connection_id)
    if conn.status != "active":
        raise Conflict("This channel needs to be reconnected before scheduling.", code="channel_not_active")
    if conn.mode != ctx.mode:
        raise Conflict("This channel was connected in a different mode.", code="mode_mismatch")
    return conn


def _event(db: Session, ctx: AppContext, sched: Schedule, event_type: str, **details: Any) -> None:
    activity.record(db, user_id=sched.user_id, resource_type="schedule", resource_id=sched.id,
                    event_type=event_type, at=ctx.clock.now(), title=sched.title, **details)


def owned_schedule(db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID, *, lock: bool = False) -> Schedule:
    stmt = select(Schedule).where(Schedule.id == schedule_id, Schedule.user_id == user_id,
                                  Schedule.deleted_at.is_(None))
    if lock:
        stmt = stmt.with_for_update()
    sched = db.scalar(stmt)
    if not sched:
        raise NotFound("Schedule")
    return sched


def locked_pair(db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID) -> tuple[Schedule, PublishJob | None]:
    """Lock job then schedule (global lock order)."""
    owned_schedule(db, user_id, schedule_id)  # 404 before taking locks
    job = db.scalar(select(PublishJob).where(PublishJob.schedule_id == schedule_id,
                                             PublishJob.job_type == "publish").with_for_update())
    sched = owned_schedule(db, user_id, schedule_id, lock=True)
    return sched, job


def job_is_running(job: PublishJob | None, now: datetime) -> bool:
    return bool(job and job.state == "running" and job.lease_until and job.lease_until > now)


def _queue_job(db: Session, sched: Schedule, job: PublishJob | None, *, stage: str, run_after: datetime) -> PublishJob:
    if job is None:
        job = PublishJob(user_id=sched.user_id, schedule_id=sched.id, job_type="publish", stage=stage,
                         state="queued", run_after=run_after)
        db.add(job)
    else:
        job.stage = stage
        job.state = "queued"
        job.run_after = run_after
        job.stage_attempts = 0
        job.lease_until = None
        job.lease_token = None
        job.finished_at = None
    sched.current_stage = stage
    return job


# --------------------------------------------------------------------------------------- create
def create(
    ctx: AppContext, db: Session, user_id: uuid.UUID, body: dict[str, Any], idem_key: str
) -> tuple[Schedule, bool]:
    if not idem_key or not (8 <= len(idem_key) <= 80) or not re.match(r"^[A-Za-z0-9_.:-]+$", idem_key):
        raise Invalid("An Idempotency-Key header (8–80 safe characters) is required.",
                      field_errors={"Idempotency-Key": "Missing or invalid"})
    existing = db.scalar(select(Schedule).where(Schedule.user_id == user_id, Schedule.idempotency_key == idem_key))
    if existing:
        if existing.video_id != body["video_id"] or existing.title != " ".join(str(body.get("title", "")).split()):
            raise Conflict("This Idempotency-Key was already used for a different request.",
                           code="idempotency_key_reused")
        return existing, False
    meta = clean_metadata(body)
    video, thumb = _check_assets(ctx, db, user_id, body["project_id"], body["video_id"], body.get("thumbnail_id"))
    conn = _check_connection(ctx, db, user_id, body["connection_id"])
    approve = bool(body.get("approve"))
    visibility, strategy = body["target_visibility"], body["release_strategy"]
    if body.get("made_for_kids") is None:
        raise Invalid("Answer whether the video is made for kids.", field_errors={"made_for_kids": "Required"})
    if body.get("contains_synthetic_media") is None:
        raise Invalid("Answer the altered/synthetic content question.",
                      field_errors={"contains_synthetic_media": "Required"})
    _approval_checks(body, visibility, approve)
    scheduled, upload_after = compute_times(ctx, local_time=body["local_time"], tz=body["timezone"],
                                            fold=body.get("fold"), strategy=strategy, visibility=visibility)
    repeat = db.scalar(select(func.count()).select_from(Schedule).where(
        Schedule.user_id == user_id, Schedule.video_id == video.id, Schedule.connection_id == conn.id,
        Schedule.deleted_at.is_(None), Schedule.state.notin_([S.CANCELLED, S.FAILED])))
    if repeat and not body.get("confirm_repeat"):
        raise Conflict("This video is already scheduled or published on this channel. Confirm to publish it "
                       "again.", code="repeat_requires_confirmation")
    fault = body.get("demo_fault") or None
    if fault and not (ctx.settings.is_demo and ctx.settings.demo_fault_injection and fault in FAULTS):
        raise Invalid("Fault injection is only available in demo mode.", field_errors={"demo_fault": "Not allowed"})
    now = ctx.clock.now()
    sched = Schedule(
        user_id=user_id, project_id=body["project_id"], video_id=video.id, thumbnail_id=thumb.id if thumb else None,
        connection_id=conn.id, mode=ctx.mode, **meta,
        made_for_kids=bool(body["made_for_kids"]), contains_synthetic_media=bool(body["contains_synthetic_media"]),
        target_visibility=visibility, release_strategy=strategy, timezone=body["timezone"],
        local_time_text=local_text(scheduled, body["timezone"]), scheduled_at_utc=scheduled,
        upload_after_utc=upload_after, state=S.DRAFT, idempotency_key=idem_key,
        repeat_confirmed=bool(repeat), demo_fault=fault, thumbnail_status="pending" if thumb else "none",
        created_at=now, updated_at=now,
    )
    db.add(sched)
    db.flush()
    _event(db, ctx, sched, "schedule.created", draft=not approve)
    if approve:
        _approve(ctx, db, sched, None)
    db.commit()
    return sched, True


def _approval_checks(body: dict[str, Any], visibility: str, approve: bool) -> None:
    if not approve:
        return
    if not body.get("confirm_rights"):
        raise Invalid("Confirm you own or have rights to publish this video.",
                      field_errors={"confirm_rights": "Required to approve"})
    if visibility == "public" and not body.get("confirm_public"):
        raise Invalid("Confirm that this video should become public.",
                      field_errors={"confirm_public": "Required for public videos"})


def _approve(ctx: AppContext, db: Session, sched: Schedule, job: PublishJob | None) -> None:
    S.transition(sched, S.SCHEDULED)
    sched.approved_at = ctx.clock.now()
    _queue_job(db, sched, job, stage="upload", run_after=sched.upload_after_utc)
    _event(db, ctx, sched, "schedule.approved", scheduled_at=sched.scheduled_at_utc.isoformat(),
           visibility=sched.target_visibility, strategy=sched.release_strategy)


def approve(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID, body: dict[str, Any]) -> Schedule:
    sched, job = locked_pair(db, user_id, schedule_id)
    if sched.state != S.DRAFT:
        raise Conflict("Only drafts can be approved.", code="not_draft")
    if body.get("version") != sched.version:
        raise Conflict("This schedule changed. Reload and review it again.", code="version_conflict")
    _approval_checks(body, sched.target_visibility, True)
    _check_connection(ctx, db, user_id, sched.connection_id)
    _check_assets(ctx, db, user_id, sched.project_id, sched.video_id, sched.thumbnail_id)
    if sched.scheduled_at_utc < ctx.clock.now() + MIN_LEAD:
        raise Invalid("The scheduled time has passed. Edit the time first.", code="time_in_past",
                      field_errors={"local_time": "Choose a future time"})
    sched.upload_after_utc = max(sched.upload_after_utc, ctx.clock.now())
    _approve(ctx, db, sched, job)
    sched.version += 1
    db.commit()
    return sched


# ----------------------------------------------------------------------------------------- edit
EDITABLE_LOCAL = {"title", "description", "tags", "category_id", "default_language", "made_for_kids",
                  "contains_synthetic_media", "target_visibility", "release_strategy", "local_time", "timezone",
                  "fold", "video_id", "thumbnail_id", "connection_id", "confirm_public"}
EDITABLE_ARMED = {"title", "description", "tags", "category_id", "local_time", "timezone", "fold"}


def update(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID, body: dict[str, Any]) -> Schedule:
    sched, job = locked_pair(db, user_id, schedule_id)
    if body.get("version") != sched.version:
        raise Conflict("This schedule was changed elsewhere. Reload to see the latest version.",
                       code="version_conflict")
    changes = {k: v for k, v in body.items() if k in EDITABLE_LOCAL and k != "version"}
    if not set(changes) - {"confirm_public"}:
        return sched
    now = ctx.clock.now()
    if job_is_running(job, now):
        raise Conflict("The worker is processing this schedule right now. Try again in a moment.",
                       code="job_running")
    has_remote = sched.provider_video_id is not None
    if sched.state in (S.DRAFT, S.SCHEDULED) or (sched.state in (S.NEEDS_RECONNECT, S.NEEDS_REVIEW, S.FAILED)
                                                  and not has_remote):
        return _update_local(ctx, db, sched, job, changes)
    if sched.state == S.ARMED or (sched.state == S.NEEDS_REVIEW and has_remote
                                  and sched.review_reason in {"missed_publish_time", "missed_window"}):
        return _update_remote(ctx, db, sched, job, changes)
    if sched.state == S.NEEDS_REVIEW and has_remote and set(changes) <= {"thumbnail_id"}:
        thumb = owned_asset(db, user_id, changes["thumbnail_id"]) if changes["thumbnail_id"] else None
        if thumb is None or thumb.kind != "thumbnail" or thumb.state != "ready" or thumb.project_id != sched.project_id:
            raise Invalid("Choose a verified thumbnail from this project.", field_errors={"thumbnail_id": "Invalid"})
        sched.thumbnail_id = thumb.id
        sched.thumbnail_status = "pending"
        sched.version += 1
        sched.updated_at = now
        _event(db, ctx, sched, "schedule.thumbnail_replaced")
        db.commit()
        return sched
    raise Conflict(f"A schedule that is '{S.display(sched).label}' cannot be edited now.", code="not_editable")


def _update_local(ctx, db, sched: Schedule, job, changes: dict[str, Any]) -> Schedule:
    merged = {
        "title": sched.title, "description": sched.description, "tags": sched.tags,
        "category_id": sched.category_id, "default_language": sched.default_language,
    }
    merged.update({k: v for k, v in changes.items() if k in merged})
    meta = clean_metadata(merged)
    video_id = changes.get("video_id", sched.video_id)
    thumb_id = changes["thumbnail_id"] if "thumbnail_id" in changes else sched.thumbnail_id
    _check_assets(ctx, db, sched.user_id, sched.project_id, video_id, thumb_id)
    conn_id = changes.get("connection_id", sched.connection_id)
    _check_connection(ctx, db, sched.user_id, conn_id)
    visibility = changes.get("target_visibility", sched.target_visibility)
    strategy = changes.get("release_strategy", sched.release_strategy)
    tz = changes.get("timezone", sched.timezone)
    local = changes.get("local_time", sched.local_time_text)
    timing_changed = {"local_time", "timezone", "fold", "release_strategy", "target_visibility"} & set(changes)
    if timing_changed or sched.state != S.DRAFT:
        scheduled, upload_after = compute_times(ctx, local_time=local, tz=tz, fold=changes.get("fold"),
                                                strategy=strategy, visibility=visibility)
    else:
        scheduled, upload_after = sched.scheduled_at_utc, sched.upload_after_utc
    if visibility == "public" and sched.target_visibility != "public" and sched.state != S.DRAFT \
            and not changes.get("confirm_public"):
        raise Invalid("Confirm that this video should become public.",
                      field_errors={"confirm_public": "Required for public videos"})
    for k, v in meta.items():
        setattr(sched, k, v)
    for k in ("made_for_kids", "contains_synthetic_media"):
        if k in changes and changes[k] is not None:
            setattr(sched, k, bool(changes[k]))
    sched.video_id, sched.thumbnail_id, sched.connection_id = video_id, thumb_id, conn_id
    sched.thumbnail_status = "pending" if thumb_id else "none"
    sched.target_visibility, sched.release_strategy, sched.timezone = visibility, strategy, tz
    sched.scheduled_at_utc, sched.upload_after_utc = scheduled, upload_after
    sched.local_time_text = local_text(scheduled, tz)
    if sched.state in (S.NEEDS_RECONNECT, S.NEEDS_REVIEW, S.FAILED):
        # Rescheduling an entry that never reached YouTube: back to a clean scheduled upload.
        S.transition(sched, S.SCHEDULED)
        sched.review_reason = None
        sched.last_error_code = sched.last_error_message = None
        job.resumable_uri_enc = None
        job.confirmed_offset = 0
        job.final_chunk_sent = False
    if sched.state == S.SCHEDULED and job is not None:
        _queue_job(db, sched, job, stage="upload", run_after=upload_after)  # invalidates the old run time
    sched.version += 1
    sched.updated_at = ctx.clock.now()
    _event(db, ctx, sched, "schedule.updated", fields=sorted(changes),
           scheduled_at=sched.scheduled_at_utc.isoformat())
    db.commit()
    return sched


def _update_remote(ctx, db, sched: Schedule, job: PublishJob, changes: dict[str, Any]) -> Schedule:
    disallowed = set(changes) - EDITABLE_ARMED - {"confirm_public"}
    if disallowed:
        raise Conflict("The video is already on YouTube: only title, description, tags, category and the release "
                       "time can change. Cancel and create a new schedule to change the video or channel.",
                       code="remote_locked", field_errors={k: "Locked after upload" for k in disallowed})
    merged = {"title": sched.title, "description": sched.description, "tags": sched.tags,
              "category_id": sched.category_id, "default_language": sched.default_language}
    merged.update({k: v for k, v in changes.items() if k in merged})
    meta = clean_metadata(merged)
    pending: dict[str, Any] = {k: v for k, v in meta.items() if getattr(sched, k) != v}
    if {"local_time", "timezone", "fold"} & set(changes):
        if sched.release_strategy != "publish_at_time":
            raise Conflict("Only a native scheduled release can be moved after upload.", code="remote_locked")
        tz = changes.get("timezone", sched.timezone)
        scheduled = to_utc(changes.get("local_time", sched.local_time_text), tz, changes.get("fold"))
        if scheduled < ctx.clock.now() + timedelta(minutes=5):
            raise Invalid("Move the release at least 5 minutes into the future.",
                          field_errors={"local_time": "Too soon"})
        pending["scheduled_at_utc"] = scheduled.isoformat()
        pending["timezone"] = tz
    if not pending:
        return sched
    sched.pending_changes = pending
    stage = "update_remote"
    if sched.state == S.NEEDS_REVIEW:
        S.transition(sched, S.RETRY_WAIT)
        sched.review_reason = None
        if "scheduled_at_utc" in pending:
            sched.scheduled_at_utc = datetime.fromisoformat(pending.pop("scheduled_at_utc"))
            sched.timezone = pending.pop("timezone")
            sched.local_time_text = local_text(sched.scheduled_at_utc, sched.timezone)
        stage = "update_remote" if pending else "release"
        sched.pending_changes = pending or None
    _queue_job(db, sched, job, stage=stage, run_after=ctx.clock.now())
    sched.version += 1
    sched.updated_at = ctx.clock.now()
    _event(db, ctx, sched, "schedule.remote_change_requested", fields=sorted(pending))
    db.commit()
    return sched


# --------------------------------------------------------------------------------------- cancel
def cancel(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID) -> Schedule:
    sched, job = locked_pair(db, user_id, schedule_id)
    now = ctx.clock.now()
    if sched.state in (S.CANCELLED, S.CANCEL_REQUESTED):
        return sched  # idempotent
    if sched.state == S.COMPLETED:
        raise Conflict("This video already finished publishing; it cannot be cancelled here. Manage it in "
                       "YouTube Studio.", code="already_completed")
    if job_is_running(job, now):
        S.transition(sched, S.CANCEL_REQUESTED)
        sched.cancel_requested_at = now
        _event(db, ctx, sched, "schedule.cancel_requested", while_stage=job.stage)
    elif sched.provider_video_id is None and sched.state in NO_REMOTE_CANCELLABLE:
        _finish_cancel(ctx, db, sched, job, note="Cancelled before anything was sent to YouTube.")
    elif sched.state == S.ARMED or (sched.observed_publish_at is not None):
        S.transition(sched, S.CANCEL_REQUESTED)
        sched.cancel_requested_at = now
        _queue_job(db, sched, job, stage="disarm", run_after=now)
        _event(db, ctx, sched, "schedule.cancel_requested", action="disarm")
    else:
        # Remote video exists but was never given a release time: it is private and stays private.
        sched.cancel_requested_at = now
        _finish_cancel(ctx, db, sched, job, note="The uploaded video stays private on YouTube (it was never "
                                                   "scheduled for release). Delete it in YouTube Studio if needed.")
    sched.version += 1
    sched.updated_at = now
    db.commit()
    return sched


def _finish_cancel(ctx, db, sched: Schedule, job: PublishJob | None, *, note: str) -> None:
    S.transition(sched, S.CANCELLED)
    sched.cancelled_at = ctx.clock.now()
    sched.current_stage = "done"
    sched.last_error_message = note
    if job is not None:
        job.state = "cancelled"
        job.finished_at = ctx.clock.now()
        job.lease_until = None
    _event(db, ctx, sched, "schedule.cancelled", note=note)


# --------------------------------------------------------------------------------------- delete
def delete(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID) -> None:
    sched, job = locked_pair(db, user_id, schedule_id)
    now = ctx.clock.now()
    if sched.state in (S.DRAFT, S.SCHEDULED) and not job_is_running(job, now):
        if sched.state == S.SCHEDULED:
            _finish_cancel(ctx, db, sched, job, note="Deleted before upload.")
    elif sched.state not in (S.COMPLETED, S.CANCELLED, S.FAILED):
        raise Conflict("Cancel this schedule first; it is still active.", code="schedule_active")
    sched.deleted_at = now
    sched.version += 1
    _event(db, ctx, sched, "schedule.deleted",
           note="Local record archived. Nothing was deleted on YouTube." if sched.provider_video_id else None)
    db.commit()


# ---------------------------------------------------------------------------------------- retry
def retry(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID, body: dict[str, Any]) -> Schedule:
    sched, job = locked_pair(db, user_id, schedule_id)
    now = ctx.clock.now()
    if job is None:
        raise Conflict("This schedule has not been approved yet.", code="not_approved")
    if job_is_running(job, now):
        return sched  # idempotent: already working on it
    state = sched.state
    if state == S.RETRY_WAIT:
        job.run_after = now
        _event(db, ctx, sched, "schedule.retry_now")
    elif state == S.NEEDS_RECONNECT:
        raise Conflict("Reconnect the channel first; queued work resumes automatically.", code="reconnect_first")
    elif state in (S.FAILED, S.NEEDS_REVIEW):
        reason = sched.review_reason
        public_now = sched.target_visibility == "public" and sched.scheduled_at_utc < now
        if public_now and not body.get("confirm_publish_now"):
            raise Conflict("The original release time has passed. Confirm that the video may be published now.",
                           code="confirm_publish_now_required")
        if reason == "ambiguous_upload" or (sched.provider_video_id is None and job.final_chunk_sent):
            if not body.get("confirm_new_upload"):
                raise Conflict("The earlier upload may already exist on YouTube. Check YouTube Studio first, then "
                               "link its video ID or confirm a new upload (possible duplicate).",
                               code="confirm_new_upload_required")
            job.resumable_uri_enc = None
            job.confirmed_offset = 0
            job.final_chunk_sent = False
            stage = "upload"
        elif reason == "thumbnail_failed":
            stage = "finalize"
        elif sched.provider_video_id is None:
            stage = "upload"
        else:
            stage = sched.current_stage if sched.current_stage in {"processing", "finalize", "release", "watch",
                                                                   "update_remote", "disarm"} else "processing"
            if stage == "watch":
                stage = "release"
        if body.get("confirm_publish_now"):
            job.payload = {**(job.payload or {}), "late_ok": True}
        if public_now and sched.release_strategy == "publish_at_time":
            sched.release_strategy = "upload_at_time"  # publish now = immediate visibility change
        S.transition(sched, S.RETRY_WAIT)
        sched.review_reason = None
        sched.last_error_code = None
        _queue_job(db, sched, job, stage=stage, run_after=now)
        _event(db, ctx, sched, "schedule.retry_approved", stage=stage,
               publish_now=bool(body.get("confirm_publish_now")), new_upload=bool(body.get("confirm_new_upload")))
    else:
        raise Conflict(f"Retry is not available while '{S.display(sched).label}'.", code="not_retryable")
    sched.version += 1
    sched.updated_at = now
    db.commit()
    return sched


def accept_default_thumbnail(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID) -> Schedule:
    sched, job = locked_pair(db, user_id, schedule_id)
    if sched.state != S.NEEDS_REVIEW or sched.review_reason != "thumbnail_failed":
        raise Conflict("There is no thumbnail decision pending.", code="not_applicable")
    sched.thumbnail_status = "accepted_default"
    if sched.target_visibility == "public" and sched.scheduled_at_utc < ctx.clock.now() \
            and sched.release_strategy == "publish_at_time":
        sched.release_strategy = "upload_at_time"
    S.transition(sched, S.RETRY_WAIT)
    sched.review_reason = None
    _queue_job(db, sched, job, stage="release", run_after=ctx.clock.now())
    sched.version += 1
    _event(db, ctx, sched, "schedule.default_thumbnail_accepted")
    db.commit()
    return sched


# ------------------------------------------------------------------------------------ reconcile
def reconcile(ctx: AppContext, db: Session, user_id: uuid.UUID, schedule_id: uuid.UUID,
              video_id: str | None) -> Schedule:
    """Re-read the remote video (or link a video ID the user found in YouTube Studio after an ambiguous
    upload) and record the *observed* state. Never uploads."""
    sched, job = locked_pair(db, user_id, schedule_id)
    now = ctx.clock.now()
    if job_is_running(job, now):
        raise Conflict("The worker is processing this schedule right now. Try again in a moment.",
                       code="job_running")
    target = sched.provider_video_id
    if video_id:
        if sched.provider_video_id and sched.provider_video_id != video_id:
            raise Conflict("This schedule is already linked to a different video.", code="already_linked")
        if not re.match(r"^[A-Za-z0-9_-]{6,40}$", video_id):
            raise Invalid("Enter a valid YouTube video ID.", field_errors={"video_id": "Invalid"})
        target = video_id
    if not target:
        raise Conflict("There is no YouTube video to reconcile yet.", code="no_remote_video")
    conn = db.get(YouTubeConnection, sched.connection_id)
    db.commit()  # release locks during the network call
    try:
        token = access_token(ctx, conn.id)
        remote = ctx.youtube.get_video(token, target)
    except ReconnectRequired:
        raise Conflict("Reconnect the channel to read the video's state.", code="reconnect_first") from None
    except ProviderError as exc:
        raise Conflict(f"YouTube could not be read right now ({exc.code}).", code="provider_unavailable") from None
    sched, job = locked_pair(db, user_id, schedule_id)
    if remote is None:
        if video_id:
            raise Invalid("That video was not found on the connected channel.", field_errors={"video_id": "Not found"})
        sched.observed_at = now
        if sched.state not in S.TERMINAL and sched.state != S.NEEDS_REVIEW:
            S.transition(sched, S.NEEDS_REVIEW)
            sched.review_reason = "remote_missing"
        db.commit()
        return sched
    sched.provider_video_id = remote.id
    sched.observed_privacy = remote.privacy_status
    sched.observed_publish_at = remote.publish_at
    sched.observed_upload_status = remote.upload_status
    sched.observed_processing_status = remote.processing_status
    sched.observed_at = now
    if video_id and sched.state in (S.NEEDS_REVIEW, S.FAILED):
        # Linked the video found in Studio: continue from processing, never re-upload.
        S.transition(sched, S.RETRY_WAIT)
        sched.review_reason = None
        job.resumable_uri_enc = None
        _queue_job(db, sched, job, stage="processing", run_after=now)
    elif sched.state in (S.NEEDS_REVIEW,) and remote.processed and (
            remote.privacy_status == sched.target_visibility and remote.publish_at is None):
        S.transition(sched, S.COMPLETED)
        sched.completed_at = now
        if remote.privacy_status != "private":
            sched.verified_visible_at = now
        sched.review_reason = None
        job.state = "succeeded"
        sched.current_stage = "done"
    _event(db, ctx, sched, "schedule.reconciled", observed_privacy=remote.privacy_status,
           linked=bool(video_id))
    sched.version += 1
    db.commit()
    return sched


# ------------------------------------------------------------------------- reconnect / disconnect
def resume_after_reconnect(ctx: AppContext, db: Session, connection_id: uuid.UUID) -> int:
    now = ctx.clock.now()
    resumed = 0
    jobs = db.scalars(select(PublishJob).join(Schedule, Schedule.id == PublishJob.schedule_id).where(
        Schedule.connection_id == connection_id, Schedule.state == S.NEEDS_RECONNECT).with_for_update())
    for job in jobs:
        sched = db.get(Schedule, job.schedule_id, with_for_update=True)
        if sched.provider_video_id is None and job.stage == "upload":
            late_public = sched.target_visibility == "public" and \
                sched.scheduled_at_utc + timedelta(minutes=ctx.settings.late_grace_minutes) < now
            if late_public:
                S.transition(sched, S.NEEDS_REVIEW)
                sched.review_reason = "missed_window"
                job.state = "blocked"
            else:
                S.transition(sched, S.SCHEDULED)
                _queue_job(db, sched, job, stage="upload", run_after=max(sched.upload_after_utc, now))
        else:
            S.transition(sched, S.RETRY_WAIT)
            _queue_job(db, sched, job, stage=job.stage, run_after=now)
        sched.last_error_code = None
        sched.version += 1
        _event(db, ctx, sched, "schedule.resumed_after_reconnect")
        resumed += 1
    return resumed


def disconnect_impact(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID) -> dict[str, Any]:
    rows = db.scalars(select(Schedule).where(
        Schedule.user_id == user_id, Schedule.connection_id == connection_id, Schedule.deleted_at.is_(None),
        Schedule.state.notin_([S.COMPLETED, S.CANCELLED, S.FAILED]))).all()
    def item(s: Schedule) -> dict[str, Any]:
        return {"id": str(s.id), "title": s.title, "state": s.state, "label": S.display(s).label,
                "scheduled_at_utc": s.scheduled_at_utc.isoformat(), "has_remote_video": bool(s.provider_video_id)}
    return {
        "local_only": [item(s) for s in rows if s.provider_video_id is None and s.state not in (S.UPLOADING,)],
        "in_flight": [item(s) for s in rows if s.state in (S.UPLOADING, S.PROCESSING, S.READY_REMOTE,
                                                           S.CANCEL_REQUESTED)],
        "armed": [item(s) for s in rows if s.state == S.ARMED or s.observed_publish_at is not None],
        "remote_private": [item(s) for s in rows if s.provider_video_id and s.state not in
                           (S.ARMED, S.UPLOADING, S.PROCESSING, S.READY_REMOTE, S.CANCEL_REQUESTED)
                           and s.observed_publish_at is None],
    }
