"""Owned product projects: CRUD with optimistic versioning, image ordering and the external brief."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .. import activity
from ..context import AppContext
from ..deps import Principal, check_csrf, current_user, get_ctx, get_db
from ..errors import Conflict, Invalid
from ..media import service as media
from ..media.router import AssetOut
from ..models import MediaAsset, Project, Schedule

router = APIRouter(prefix="/projects", tags=["projects"])


def _clean_list(values: list[str], *, max_items: int, max_len: int) -> list[str]:
    out: list[str] = []
    for v in values:
        v = " ".join(str(v).split())[:max_len]
        if v and v.lower() not in {o.lower() for o in out}:
            out.append(v)
    return out[:max_items]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brand: str = Field(default="", max_length=120)
    category: str = Field(default="", max_length=80)
    price_text: str = Field(default="", max_length=60)
    description: str = Field(default="", max_length=5000)
    features: list[str] = Field(default_factory=list, max_length=20)
    target_audience: str = Field(default="", max_length=300)
    keywords: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Enter a product name")
        return v

    @field_validator("features")
    @classmethod
    def _features(cls, v: list[str]) -> list[str]:
        return _clean_list(v, max_items=20, max_len=160)

    @field_validator("keywords")
    @classmethod
    def _keywords(cls, v: list[str]) -> list[str]:
        return _clean_list(v, max_items=30, max_len=40)


class ProjectPatch(ProjectIn):
    name: str | None = Field(default=None, min_length=1, max_length=120)  # type: ignore[assignment]
    version: int

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return " ".join(v.split()) if v is not None else v


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    brand: str
    category: str
    price_text: str
    description: str
    features: list[str]
    target_audience: str
    keywords: list[str]
    version: int
    created_at: datetime
    updated_at: datetime


class ReorderIn(BaseModel):
    order: list[uuid.UUID] = Field(min_length=1, max_length=50)


def _cursor(updated_at: datetime, pid: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{updated_at.isoformat()}|{pid}".encode()).decode()


def _parse_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        ts, pid = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(ts), uuid.UUID(pid)
    except (ValueError, UnicodeDecodeError):
        raise Invalid("Invalid cursor.", field_errors={"cursor": "Invalid cursor"}) from None


@router.get("")
def list_projects(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=24, ge=1, le=100),
    cursor: str | None = None,
    principal: Principal = Depends(current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Project).where(Project.user_id == principal.id, Project.archived_at.is_(None))
    if q.strip():
        like = f"%{q.strip().replace('%', '').replace('_', '')}%"
        stmt = stmt.where(or_(Project.name.ilike(like), Project.brand.ilike(like), Project.category.ilike(like)))
    if cursor:
        ts, pid = _parse_cursor(cursor)
        stmt = stmt.where(or_(Project.updated_at < ts, and_(Project.updated_at == ts, Project.id < pid)))
    projects = list(db.scalars(stmt.order_by(Project.updated_at.desc(), Project.id.desc()).limit(limit + 1)))
    has_more = len(projects) > limit
    projects = projects[:limit]
    ids = [p.id for p in projects]
    counts: dict[tuple[uuid.UUID, str], int] = {}
    covers: dict[uuid.UUID, uuid.UUID] = {}
    if ids:
        for pid, kind, n in db.execute(
            select(MediaAsset.project_id, MediaAsset.kind, func.count())
            .where(MediaAsset.project_id.in_(ids), MediaAsset.state == "ready")
            .group_by(MediaAsset.project_id, MediaAsset.kind)
        ):
            counts[(pid, kind)] = n
        for asset in db.scalars(
            select(MediaAsset).where(MediaAsset.project_id.in_(ids), MediaAsset.kind == "image",
                                     MediaAsset.state == "ready")
            .order_by(MediaAsset.project_id, MediaAsset.sort_order, MediaAsset.created_at)
        ):
            covers.setdefault(asset.project_id, asset.id)
    items = [
        {
            **ProjectOut.model_validate(p).model_dump(mode="json"),
            "image_count": counts.get((p.id, "image"), 0),
            "video_count": counts.get((p.id, "video"), 0),
            "cover_asset_id": covers.get(p.id),
        }
        for p in projects
    ]
    next_cursor = _cursor(projects[-1].updated_at, projects[-1].id) if has_more and projects else None
    return {"items": items, "next_cursor": next_cursor}


@router.post("", status_code=201, response_model=ProjectOut)
def create_project(body: ProjectIn, request: Request, principal: Principal = Depends(current_user),
                   db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    now = ctx.clock.now()
    count = db.scalar(select(func.count()).select_from(Project).where(
        Project.user_id == principal.id, Project.archived_at.is_(None)))
    if count >= 200:
        raise Conflict("You have reached the project limit (200).", code="project_limit")
    project = Project(user_id=principal.id, created_at=now, updated_at=now, **body.model_dump())
    db.add(project)
    db.flush()
    activity.record(db, user_id=principal.id, resource_type="project", resource_id=project.id,
                    event_type="project.created", at=now, name=project.name)
    db.commit()
    return ProjectOut.model_validate(project)


@router.get("/{project_id}")
def get_project(project_id: uuid.UUID, principal: Principal = Depends(current_user), db: Session = Depends(get_db)):
    project = media.owned_project(db, principal.id, project_id)
    assets = db.scalars(
        select(MediaAsset).where(MediaAsset.project_id == project.id,
                                 MediaAsset.state.in_(["pending_upload", "verifying", "ready", "rejected"]))
        .order_by(MediaAsset.kind, MediaAsset.sort_order, MediaAsset.created_at)
    ).all()
    schedules = db.scalars(
        select(Schedule).where(Schedule.project_id == project.id, Schedule.user_id == principal.id,
                               Schedule.deleted_at.is_(None)).order_by(Schedule.scheduled_at_utc.desc()).limit(50)
    ).all()
    grouped: dict[str, list] = {"image": [], "video": [], "thumbnail": []}
    for a in assets:
        grouped[a.kind].append(AssetOut.model_validate(a))
    return {
        "project": ProjectOut.model_validate(project),
        "images": grouped["image"],
        "videos": grouped["video"],
        "thumbnails": grouped["thumbnail"],
        "schedules": [
            {"id": s.id, "title": s.title, "state": s.state, "scheduled_at_utc": s.scheduled_at_utc,
             "target_visibility": s.target_visibility, "video_id": s.video_id}
            for s in schedules
        ],
    }


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: uuid.UUID, body: ProjectPatch, request: Request,
                   principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                   ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    project = media.owned_project(db, principal.id, project_id, lock=True)
    if project.version != body.version:
        raise Conflict("This project was changed elsewhere. Reload to see the latest version.",
                       code="version_conflict")
    for key, value in body.model_dump(exclude_unset=True, exclude={"version"}).items():
        if value is not None:
            setattr(project, key, value)
    project.version += 1
    project.updated_at = ctx.clock.now()
    activity.record(db, user_id=principal.id, resource_type="project", resource_id=project.id,
                    event_type="project.updated", at=project.updated_at)
    db.commit()
    return ProjectOut.model_validate(project)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                   db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    """Archive the project and delete its files; refused while any schedule for it is still active.
    Historical schedule records (titles, links, outcomes) are kept."""
    check_csrf(request, ctx)
    project = media.owned_project(db, principal.id, project_id, lock=True)
    active = db.scalar(select(func.count()).select_from(Schedule).where(
        Schedule.project_id == project.id, Schedule.deleted_at.is_(None),
        Schedule.state.in_(media.ACTIVE_SCHEDULE_STATES)))
    if active:
        raise Conflict(f"{active} schedule(s) for this project are still active. Cancel or finish them first.",
                       code="project_in_use")
    for asset in db.scalars(select(MediaAsset).where(
            MediaAsset.project_id == project.id, MediaAsset.state != "deleted").with_for_update()):
        media.soft_delete_asset(ctx, db, asset)
    project.archived_at = ctx.clock.now()
    activity.record(db, user_id=principal.id, resource_type="project", resource_id=project.id,
                    event_type="project.deleted", at=project.archived_at, name=project.name)
    db.commit()
    return Response(status_code=204)


@router.post("/{project_id}/images/reorder")
def reorder_images(project_id: uuid.UUID, body: ReorderIn, request: Request,
                   principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                   ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    project = media.owned_project(db, principal.id, project_id, lock=True)
    images = {a.id: a for a in db.scalars(select(MediaAsset).where(
        MediaAsset.project_id == project.id, MediaAsset.kind == "image",
        MediaAsset.state.in_(["pending_upload", "verifying", "ready"])).with_for_update())}
    if set(body.order) != set(images) or len(body.order) != len(images):
        raise Invalid("The order must list every image of this project exactly once.",
                      field_errors={"order": "Mismatched image list"})
    for idx, aid in enumerate(body.order):
        images[aid].sort_order = idx
    project.updated_at = ctx.clock.now()
    db.commit()
    return {"order": body.order}


ANGLE_TEXT = {"front": "front view", "back": "back view", "left": "left side", "right": "right side",
              "top": "top view", "detail": "close-up detail", "in-use": "in use", "other": "additional view"}


@router.get("/{project_id}/brief")
def external_brief(project_id: uuid.UUID, principal: Principal = Depends(current_user),
                   db: Session = Depends(get_db)):
    """A copyable brief for an *external* video tool. This app does not generate video."""
    project = media.owned_project(db, principal.id, project_id)
    images = db.scalars(select(MediaAsset).where(
        MediaAsset.project_id == project.id, MediaAsset.kind == "image", MediaAsset.state == "ready")
        .order_by(MediaAsset.sort_order)).all()
    lines = [
        f"Product promotional video brief — {project.name}",
        "",
        f"Brand: {project.brand or '—'}   Category: {project.category or '—'}   Price: {project.price_text or '—'}",
        f"Audience: {project.target_audience or '—'}",
        "",
        "Product description:",
        project.description or "—",
    ]
    if project.features:
        lines += ["", "Key features to show:"] + [f"• {f}" for f in project.features]
    lines += ["", f"Reference images ({len(images)}):"]
    lines += [f"{i + 1}. {ANGLE_TEXT.get(a.angle or 'other', 'view')}"
              f"{' — ' + a.label if a.label else ''} ({a.original_filename})" for i, a in enumerate(images)]
    lines += [
        "",
        "Output requirements:",
        "• MP4 container, H.264 video + AAC audio, 1920×1080 (16:9) or 1080×1920 (Shorts), 15–60 seconds.",
        "• File size under 200 MiB.",
        "• Use only images and music you have the rights to. Disclose realistic AI-altered content when "
        "publishing.",
        "",
        "When the MP4 is ready, return to Video Publishing Studio and upload it to this project.",
    ]
    if project.keywords:
        lines += ["", "Keywords: " + ", ".join(project.keywords)]
    return {"brief": "\n".join(lines), "image_count": len(images)}
