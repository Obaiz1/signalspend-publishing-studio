"""Dashboard aggregates (derived from persisted records only), activity feed and health endpoints."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..context import AppContext
from ..deps import Principal, current_user, get_ctx, get_db
from ..media.service import usage_summary
from ..models import ActivityEvent, Project, PublishJob, Schedule, WorkerHeartbeat, YouTubeConnection
from ..schedules import state as S
from ..schedules.router import serialize

router = APIRouter(tags=["dashboard"])


def worker_status(ctx: AppContext, db: Session) -> dict:
    hb = db.scalar(select(WorkerHeartbeat).where(WorkerHeartbeat.stopped_at.is_(None))
                   .order_by(WorkerHeartbeat.last_seen_at.desc()).limit(1))
    if hb is None:
        hb = db.scalar(select(WorkerHeartbeat).order_by(WorkerHeartbeat.last_seen_at.desc()).limit(1))
    now = ctx.clock.now()
    if hb is None:
        return {"status": "never_seen", "last_seen_at": None, "mode": None}
    age = (now - hb.last_seen_at).total_seconds()
    status = "online" if hb.stopped_at is None and age <= ctx.settings.heartbeat_stale_seconds else (
        "stopped" if hb.stopped_at else "stale")
    return {"status": status, "last_seen_at": hb.last_seen_at, "age_seconds": int(age), "mode": hb.mode,
            "version": hb.version, "jobs_processed": hb.jobs_processed}


@router.get("/dashboard")
def dashboard(principal: Principal = Depends(current_user), db: Session = Depends(get_db),
              ctx: AppContext = Depends(get_ctx)):
    now = ctx.clock.now()
    schedules = db.scalars(select(Schedule).where(
        Schedule.user_id == principal.id, Schedule.deleted_at.is_(None))).all()
    counts = {"scheduled": 0, "pending": 0, "success": 0, "failed": 0, "cancelled": 0, "draft": 0}
    for s in schedules:
        counts[S.display(s).group] += 1
    finished = counts["success"] + counts["failed"]
    upcoming_rows = db.execute(
        select(Schedule, PublishJob, Project.name, YouTubeConnection.channel_title)
        .outerjoin(PublishJob, (PublishJob.schedule_id == Schedule.id) & (PublishJob.job_type == "publish"))
        .join(Project, Project.id == Schedule.project_id)
        .join(YouTubeConnection, YouTubeConnection.id == Schedule.connection_id)
        .where(Schedule.user_id == principal.id, Schedule.deleted_at.is_(None),
               Schedule.state.notin_([S.COMPLETED, S.CANCELLED, S.FAILED]))
        .order_by(Schedule.scheduled_at_utc).limit(8)
    ).all()
    recent_published = db.execute(
        select(Schedule, PublishJob, Project.name, YouTubeConnection.channel_title)
        .outerjoin(PublishJob, (PublishJob.schedule_id == Schedule.id) & (PublishJob.job_type == "publish"))
        .join(Project, Project.id == Schedule.project_id)
        .join(YouTubeConnection, YouTubeConnection.id == Schedule.connection_id)
        .where(Schedule.user_id == principal.id, Schedule.deleted_at.is_(None), Schedule.state == S.COMPLETED)
        .order_by(Schedule.completed_at.desc()).limit(6)
    ).all()
    channels = db.scalars(select(YouTubeConnection).where(
        YouTubeConnection.user_id == principal.id, YouTubeConnection.status != "disconnected")).all()
    events = db.scalars(select(ActivityEvent).where(ActivityEvent.user_id == principal.id)
                        .order_by(ActivityEvent.created_at.desc()).limit(12)).all()
    project_count = db.scalar(select(func.count()).select_from(Project).where(
        Project.user_id == principal.id, Project.archived_at.is_(None)))
    next7 = sum(1 for s in schedules if s.state not in (S.COMPLETED, S.CANCELLED, S.FAILED)
                and now <= s.scheduled_at_utc <= now + timedelta(days=7))
    return {
        "mode": ctx.mode,
        "server_time": now,
        "counts": counts,
        "counts_note": "All-time counts of your schedules, derived from stored records.",
        "success_rate": {"succeeded": counts["success"], "finished": finished,
                         "percent": round(100 * counts["success"] / finished, 1) if finished else None},
        "next_7_days": next7,
        "project_count": project_count,
        "upcoming": [serialize(ctx, s, j, project_name=p, channel_title=c) for s, j, p, c in upcoming_rows],
        "recent_published": [serialize(ctx, s, j, project_name=p, channel_title=c) for s, j, p, c in recent_published],
        "channels": [{"id": c.id, "channel_title": c.channel_title, "status": c.status, "simulated": c.mode == "demo",
                      "last_verified_at": c.last_verified_at} for c in channels],
        "worker": worker_status(ctx, db),
        "storage": usage_summary(ctx, db, principal.id),
        "activity": [{"id": e.id, "type": e.event_type, "at": e.created_at, "resource_type": e.resource_type,
                      "resource_id": e.resource_id, "details": e.details} for e in events],
    }


@router.get("/activity")
def activity_feed(limit: int = Query(default=50, ge=1, le=200), principal: Principal = Depends(current_user),
                  db: Session = Depends(get_db)):
    events = db.scalars(select(ActivityEvent).where(ActivityEvent.user_id == principal.id)
                        .order_by(ActivityEvent.created_at.desc()).limit(limit)).all()
    return {"items": [{"id": e.id, "type": e.event_type, "at": e.created_at, "resource_type": e.resource_type,
                       "resource_id": e.resource_id, "details": e.details} for e in events]}


@router.get("/health/live")
def live():
    return {"status": "ok"}


@router.get("/health/ready")
def ready(db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    checks = {"database": "ok", "migrations": "unknown", "storage": ctx.storage.kind, "mode": ctx.mode}
    try:
        db.execute(text("select 1"))
        rev = db.execute(text("select version_num from alembic_version")).scalar()
        checks["migrations"] = rev or "missing"
    except Exception:  # noqa: BLE001 - readiness must report, not crash
        checks["database"] = "unavailable"
        return JSONResponse({"status": "unavailable", "checks": checks}, status_code=503)
    checks["worker"] = worker_status(ctx, db)["status"]
    return {"status": "ok", "checks": checks, "simulated": ctx.settings.is_demo}
