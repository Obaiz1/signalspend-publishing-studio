"""Schedule API: list/create/edit/approve/cancel/delete/retry/reconcile and the job timeline."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..context import AppContext
from ..deps import Principal, check_csrf, current_user, get_ctx, get_db
from ..models import (
    ActivityEvent,
    MediaAsset,
    Project,
    PublishAttempt,
    PublishJob,
    Schedule,
    YouTubeConnection,
)
from . import service
from . import state as S

router = APIRouter(prefix="/schedules", tags=["schedules"])


class ScheduleIn(BaseModel):
    project_id: uuid.UUID
    video_id: uuid.UUID
    thumbnail_id: uuid.UUID | None = None
    connection_id: uuid.UUID
    title: str = Field(max_length=300)
    description: str = Field(default="", max_length=20000)
    tags: list[str] = Field(default_factory=list, max_length=60)
    category_id: str = "22"
    default_language: str | None = Field(default=None, max_length=16)
    made_for_kids: bool | None = None
    contains_synthetic_media: bool | None = None
    target_visibility: Literal["private", "unlisted", "public"] = "private"
    release_strategy: Literal["upload_at_time", "publish_at_time"] = "upload_at_time"
    local_time: str = Field(max_length=32)
    timezone: str = Field(max_length=64)
    fold: Literal[0, 1] | None = None
    approve: bool = False
    confirm_rights: bool = False
    confirm_public: bool = False
    confirm_repeat: bool = False
    demo_fault: str | None = Field(default=None, max_length=32)


class SchedulePatch(BaseModel):
    version: int
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=20000)
    tags: list[str] | None = Field(default=None, max_length=60)
    category_id: str | None = None
    default_language: str | None = Field(default=None, max_length=16)
    made_for_kids: bool | None = None
    contains_synthetic_media: bool | None = None
    target_visibility: Literal["private", "unlisted", "public"] | None = None
    release_strategy: Literal["upload_at_time", "publish_at_time"] | None = None
    local_time: str | None = Field(default=None, max_length=32)
    timezone: str | None = Field(default=None, max_length=64)
    fold: Literal[0, 1] | None = None
    video_id: uuid.UUID | None = None
    thumbnail_id: uuid.UUID | None = None
    connection_id: uuid.UUID | None = None
    confirm_public: bool = False


class ApproveIn(BaseModel):
    version: int
    confirm_rights: bool = False
    confirm_public: bool = False


class RetryIn(BaseModel):
    confirm_publish_now: bool = False
    confirm_new_upload: bool = False


class ReconcileIn(BaseModel):
    video_id: str | None = Field(default=None, max_length=40)


def serialize(ctx: AppContext, sched: Schedule, job: PublishJob | None, *, project_name: str | None = None,
              channel_title: str | None = None, video: MediaAsset | None = None) -> dict[str, Any]:
    d = S.display(sched)
    # A real link only for a video that a live run actually created; simulated IDs never become links.
    url = (f"https://www.youtube.com/watch?v={sched.provider_video_id}"
           if sched.provider_video_id and sched.mode == "live" else None)
    progress = None
    if job and job.resumable_total:
        progress = {"confirmed_bytes": job.confirmed_offset, "total_bytes": job.resumable_total}
    return {
        "id": sched.id, "version": sched.version, "mode": sched.mode, "project_id": sched.project_id,
        "project_name": project_name, "video_id": sched.video_id, "thumbnail_id": sched.thumbnail_id,
        "video_filename": video.original_filename if video else None,
        "connection_id": sched.connection_id, "channel_title": channel_title,
        "title": sched.title, "description": sched.description, "tags": sched.tags,
        "category_id": sched.category_id, "default_language": sched.default_language,
        "made_for_kids": sched.made_for_kids, "contains_synthetic_media": sched.contains_synthetic_media,
        "target_visibility": sched.target_visibility, "release_strategy": sched.release_strategy,
        "timezone": sched.timezone, "local_time": sched.local_time_text,
        "scheduled_at_utc": sched.scheduled_at_utc, "upload_after_utc": sched.upload_after_utc,
        "state": sched.state, "status_label": d.label, "status_tone": d.tone, "status_group": d.group,
        "current_stage": sched.current_stage,
        "review_reason": sched.review_reason,
        "review_message": S.REVIEW_REASONS.get(sched.review_reason or ""),
        "provider_video_id": sched.provider_video_id,
        "youtube_url": url,
        "simulated": sched.mode == "demo",
        "observed": {
            "privacy": sched.observed_privacy, "publish_at": sched.observed_publish_at,
            "upload_status": sched.observed_upload_status, "processing_status": sched.observed_processing_status,
            "at": sched.observed_at,
        },
        "thumbnail_status": sched.thumbnail_status,
        "timestamps": {
            "approved_at": sched.approved_at, "upload_started_at": sched.upload_started_at,
            "uploaded_at": sched.uploaded_at, "remote_scheduled_at": sched.remote_scheduled_at,
            "verified_visible_at": sched.verified_visible_at, "completed_at": sched.completed_at,
            "cancel_requested_at": sched.cancel_requested_at, "cancelled_at": sched.cancelled_at,
            "created_at": sched.created_at, "updated_at": sched.updated_at,
        },
        "pending_changes": sched.pending_changes,
        "last_error_code": sched.last_error_code, "last_error_message": sched.last_error_message,
        "demo_fault": sched.demo_fault,
        "job": None if job is None else {
            "stage": job.stage, "state": job.state, "attempts": job.attempts, "stage_attempts": job.stage_attempts,
            "run_after": job.run_after, "lease_until": job.lease_until, "last_error_code": job.last_error_code,
        },
        "progress": progress,
        "actions": actions(sched, job, ctx.clock.now()),
    }


def actions(sched: Schedule, job: PublishJob | None, now: datetime) -> list[str]:
    running = service.job_is_running(job, now)
    out: list[str] = []
    st = sched.state
    if st == S.DRAFT:
        out += ["edit", "approve", "delete"]
    elif st == S.SCHEDULED:
        out += ["edit", "cancel", "delete"] if not running else ["cancel"]
    elif st == S.ARMED:
        out += ["edit_remote", "cancel"] if not running else ["cancel"]
    elif st in (S.UPLOADING, S.PROCESSING, S.READY_REMOTE):
        out += ["cancel"]
    elif st == S.RETRY_WAIT:
        out += ["retry", "cancel"]
    elif st == S.NEEDS_RECONNECT:
        out += ["reconnect", "cancel"] + (["edit"] if not sched.provider_video_id else [])
    elif st == S.NEEDS_REVIEW:
        out += ["retry", "cancel", "reconcile"]
        if not sched.provider_video_id:
            out.append("edit")
        if sched.review_reason == "thumbnail_failed":
            out += ["accept_default_thumbnail", "replace_thumbnail"]
        if sched.review_reason in {"missed_publish_time", "missed_window"} and sched.provider_video_id:
            out.append("edit_remote")
    elif st == S.FAILED:
        out += ["retry", "delete"] + (["edit"] if not sched.provider_video_id else ["reconcile"])
    elif st in (S.COMPLETED, S.CANCELLED):
        out += ["delete"] + (["reconcile"] if sched.provider_video_id and st == S.COMPLETED else [])
    return out


def _detail(ctx: AppContext, db: Session, sched: Schedule) -> dict[str, Any]:
    job = db.scalar(select(PublishJob).where(PublishJob.schedule_id == sched.id, PublishJob.job_type == "publish"))
    project = db.get(Project, sched.project_id)
    conn = db.get(YouTubeConnection, sched.connection_id)
    video = db.get(MediaAsset, sched.video_id)
    return serialize(ctx, sched, job, project_name=project.name if project else None,
                     channel_title=conn.channel_title if conn else None, video=video)


@router.get("")
def list_schedules(
    group: Literal["scheduled", "pending", "success", "failed", "cancelled", "draft", "all"] = "all",
    project_id: uuid.UUID | None = None,
    start: datetime | None = Query(default=None, alias="from"),
    end: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=100, ge=1, le=500),
    principal: Principal = Depends(current_user),
    db: Session = Depends(get_db),
    ctx: AppContext = Depends(get_ctx),
):
    stmt = (
        select(Schedule, PublishJob, Project.name, YouTubeConnection.channel_title, MediaAsset)
        .outerjoin(PublishJob, (PublishJob.schedule_id == Schedule.id) & (PublishJob.job_type == "publish"))
        .join(Project, Project.id == Schedule.project_id)
        .join(YouTubeConnection, YouTubeConnection.id == Schedule.connection_id)
        .join(MediaAsset, MediaAsset.id == Schedule.video_id)
        .where(Schedule.user_id == principal.id, Schedule.deleted_at.is_(None))
        .order_by(Schedule.scheduled_at_utc.asc())
    )
    if project_id:
        stmt = stmt.where(Schedule.project_id == project_id)
    if start:
        stmt = stmt.where(Schedule.scheduled_at_utc >= start)
    if end:
        stmt = stmt.where(Schedule.scheduled_at_utc < end)
    items = []
    for sched, job, pname, ctitle, video in db.execute(stmt).all():
        data = serialize(ctx, sched, job, project_name=pname, channel_title=ctitle, video=video)
        # The status group is derived (display mapping), so filter before applying the limit.
        if group == "all" or data["status_group"] == group:
            items.append(data)
            if len(items) >= limit:
                break
    return {"items": items, "mode": ctx.mode, "server_time": ctx.clock.now()}


@router.post("", status_code=201)
def create_schedule(body: ScheduleIn, request: Request,
                    idempotency_key: str = Header(default="", alias="Idempotency-Key"),
                    principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                    ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    sched, created = service.create(ctx, db, principal.id, body.model_dump(), idempotency_key)
    return JSONResponse(_json(_detail(ctx, db, sched)), status_code=201 if created else 200)


def _json(data: Any) -> Any:
    from fastapi.encoders import jsonable_encoder

    return jsonable_encoder(data)


@router.get("/{schedule_id}")
def get_schedule(schedule_id: uuid.UUID, principal: Principal = Depends(current_user),
                 db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    return _detail(ctx, db, service.owned_schedule(db, principal.id, schedule_id))


@router.patch("/{schedule_id}")
def patch_schedule(schedule_id: uuid.UUID, body: SchedulePatch, request: Request,
                   principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                   ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    sched = service.update(ctx, db, principal.id, schedule_id, body.model_dump(exclude_unset=True))
    return _detail(ctx, db, sched)


@router.post("/{schedule_id}/approve")
def approve_schedule(schedule_id: uuid.UUID, body: ApproveIn, request: Request,
                     principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                     ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    return _detail(ctx, db, service.approve(ctx, db, principal.id, schedule_id, body.model_dump()))


@router.post("/{schedule_id}/cancel")
def cancel_schedule(schedule_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                    db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    return _detail(ctx, db, service.cancel(ctx, db, principal.id, schedule_id))


@router.delete("/{schedule_id}", status_code=204)
def delete_schedule(schedule_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                    db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    service.delete(ctx, db, principal.id, schedule_id)
    return Response(status_code=204)


@router.post("/{schedule_id}/retry")
def retry_schedule(schedule_id: uuid.UUID, body: RetryIn, request: Request,
                   principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                   ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    return _detail(ctx, db, service.retry(ctx, db, principal.id, schedule_id, body.model_dump()))


@router.post("/{schedule_id}/accept-default-thumbnail")
def accept_default_thumbnail(schedule_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                             db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    return _detail(ctx, db, service.accept_default_thumbnail(ctx, db, principal.id, schedule_id))


@router.post("/{schedule_id}/reconcile")
def reconcile_schedule(schedule_id: uuid.UUID, body: ReconcileIn, request: Request,
                       principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                       ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    return _detail(ctx, db, service.reconcile(ctx, db, principal.id, schedule_id, body.video_id))


@router.get("/{schedule_id}/events")
def schedule_events(schedule_id: uuid.UUID, principal: Principal = Depends(current_user),
                    db: Session = Depends(get_db)):
    sched = service.owned_schedule(db, principal.id, schedule_id)
    events = db.scalars(select(ActivityEvent).where(
        ActivityEvent.user_id == principal.id, ActivityEvent.resource_id == sched.id)
        .order_by(ActivityEvent.created_at.asc()).limit(300)).all()
    job = db.scalar(select(PublishJob).where(PublishJob.schedule_id == sched.id, PublishJob.job_type == "publish"))
    attempts = []
    if job:
        attempts = db.scalars(select(PublishAttempt).where(PublishAttempt.job_id == job.id)
                              .order_by(PublishAttempt.started_at.asc()).limit(300)).all()
    return {
        "events": [{"id": e.id, "type": e.event_type, "at": e.created_at, "details": e.details} for e in events],
        "attempts": [
            {"id": a.id, "stage": a.stage, "started_at": a.started_at, "ended_at": a.ended_at,
             "outcome": a.outcome, "reason_code": a.reason_code, "reason": a.reason, "http_status": a.http_status,
             "bytes_confirmed": a.bytes_confirmed}
            for a in attempts
        ],
    }
