"""Media library, signed uploads/previews and the demo-only local blob endpoint."""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from ..context import AppContext
from ..deps import Principal, check_csrf, current_user, get_ctx, get_db
from ..errors import Invalid, NotFound
from ..models import MediaAsset, Project
from . import service
from .storage import LocalStorage

router = APIRouter(tags=["media"])


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    project_id: uuid.UUID
    kind: str
    angle: str | None
    label: str
    sort_order: int
    original_filename: str
    mime: str | None
    declared_mime: str
    size_bytes: int | None
    declared_size: int
    sha256: str | None
    width: int | None
    height: int | None
    duration_ms: int | None
    video_codec: str | None
    audio_codec: str | None
    state: str
    reject_reason: str | None
    is_sample: bool
    created_at: datetime
    verified_at: datetime | None


class InitUploadIn(BaseModel):
    project_id: uuid.UUID
    kind: Literal["image", "video", "thumbnail"]
    filename: str = Field(min_length=1, max_length=255)
    mime: str = Field(min_length=3, max_length=64)
    size: int = Field(gt=0, le=10 * 1024**3)
    angle: str | None = None
    label: str = Field(default="", max_length=120)


class AssetPatchIn(BaseModel):
    angle: str | None = None
    label: str | None = Field(default=None, max_length=120)


@router.get("/media")
def list_media(
    kind: Literal["image", "video", "thumbnail"] | None = None,
    project_id: uuid.UUID | None = None,
    include_rejected: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    principal: Principal = Depends(current_user),
    db: Session = Depends(get_db),
    ctx: AppContext = Depends(get_ctx),
):
    states = ["pending_upload", "verifying", "ready"] + (["rejected"] if include_rejected else [])
    stmt = (
        select(MediaAsset, Project.name)
        .join(Project, Project.id == MediaAsset.project_id)
        .where(MediaAsset.user_id == principal.id, MediaAsset.state.in_(states), Project.archived_at.is_(None))
        .order_by(MediaAsset.created_at.desc())
        .limit(limit)
    )
    if kind:
        stmt = stmt.where(MediaAsset.kind == kind)
    if project_id:
        stmt = stmt.where(MediaAsset.project_id == project_id)
    items = [{**AssetOut.model_validate(a).model_dump(mode="json"), "project_name": name}
             for a, name in db.execute(stmt).all()]
    return {"items": items, "usage": service.usage_summary(ctx, db, principal.id)}


@router.get("/media/usage")
def usage(principal: Principal = Depends(current_user), db: Session = Depends(get_db),
          ctx: AppContext = Depends(get_ctx)):
    return service.usage_summary(ctx, db, principal.id)


@router.get("/media/{asset_id}")
def get_media(asset_id: uuid.UUID, principal: Principal = Depends(current_user), db: Session = Depends(get_db)):
    asset = service.owned_asset(db, principal.id, asset_id)
    schedules = service.referencing_schedules(db, asset)
    project = db.get(Project, asset.project_id)
    return {
        "asset": AssetOut.model_validate(asset),
        "project_name": project.name if project else None,
        "schedules": [
            {"id": s.id, "title": s.title, "state": s.state, "scheduled_at_utc": s.scheduled_at_utc,
             "role": "video" if s.video_id == asset.id else "thumbnail"}
            for s in schedules
        ],
    }


@router.patch("/media/{asset_id}", response_model=AssetOut)
def patch_media(asset_id: uuid.UUID, body: AssetPatchIn, request: Request,
                principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    asset = service.owned_asset(db, principal.id, asset_id, lock=True)
    if body.angle is not None:
        if asset.kind != "image" or body.angle not in service.ANGLES:
            raise Invalid("Some fields need attention.", field_errors={"angle": "Choose a listed angle"})
        asset.angle = body.angle
    if body.label is not None:
        asset.label = body.label.strip()
    db.commit()
    return AssetOut.model_validate(asset)


@router.delete("/media/{asset_id}", status_code=204)
def delete_media(asset_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                 db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    service.delete_asset(ctx, db, principal.id, asset_id)
    return Response(status_code=204)


@router.post("/media/uploads/init", status_code=201)
def init_upload(body: InitUploadIn, request: Request, principal: Principal = Depends(current_user),
                db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    asset, intent, upload = service.init_upload(
        ctx, db, principal.id, project_id=body.project_id, kind=body.kind, filename=body.filename,
        mime=body.mime, size=body.size, angle=body.angle, label=body.label,
    )
    return JSONResponse(
        {"asset": AssetOut.model_validate(asset).model_dump(mode="json"), "upload": upload,
         "expires_at": intent.expires_at.isoformat(),
         "note": "Upload restarts from the beginning if interrupted (single signed PUT)."},
        status_code=201, headers={"Cache-Control": "no-store"},
    )


@router.post("/media/uploads/{asset_id}/complete", response_model=AssetOut)
def complete_upload(asset_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                    db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    return AssetOut.model_validate(service.complete_upload(ctx, db, principal.id, asset_id))


@router.post("/media/uploads/{asset_id}/abort", status_code=204)
def abort_upload(asset_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                 db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    service.abort_upload(ctx, db, principal.id, asset_id)
    return Response(status_code=204)


@router.get("/media/{asset_id}/preview")
def preview(asset_id: uuid.UUID, principal: Principal = Depends(current_user), db: Session = Depends(get_db),
            ctx: AppContext = Depends(get_ctx)):
    return JSONResponse(jsonable(service.preview(ctx, db, principal.id, asset_id)),
                        headers={"Cache-Control": "no-store"})


def jsonable(data: dict) -> dict:
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in data.items()}


# --------------------------------------------------------------------- demo-only local blob store
def _cors(ctx: AppContext, request: Request) -> dict[str, str]:
    origin = request.headers.get("origin", "")
    if origin.rstrip("/") in ctx.settings.allowed_origins:
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, PUT, HEAD",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        }
    return {}


def _local(ctx: AppContext) -> LocalStorage:
    if not isinstance(ctx.storage, LocalStorage):
        raise NotFound()
    return ctx.storage


@router.options("/media/blob/{token}", include_in_schema=False)
def blob_options(token: str, request: Request, ctx: AppContext = Depends(get_ctx)):
    _local(ctx)
    return Response(status_code=204, headers=_cors(ctx, request))


@router.put("/media/blob/{token}", include_in_schema=False)
async def blob_put(token: str, request: Request, ctx: AppContext = Depends(get_ctx)):
    """Demo stand-in for an R2 presigned PUT: verifies the signed capability, enforces the signed
    Content-Type and byte cap while streaming to disk, then publishes the file atomically."""
    store = _local(ctx)
    headers = _cors(ctx, request)
    try:
        claims = store.verify_token(token, "PUT")
    except (PermissionError, ValueError, KeyError):
        return JSONResponse({"code": "signature_invalid", "message": "Upload link is invalid or expired."},
                            status_code=403, headers=headers)
    if request.headers.get("content-type", "").split(";")[0].strip() != claims["ct"]:
        return JSONResponse({"code": "content_type_mismatch", "message": "Content-Type does not match."},
                            status_code=403, headers=headers)
    limit = int(claims["n"])
    path = store.open_file(claims["k"])
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + f".{uuid.uuid4().hex[:8]}.part")
    fh = await run_in_threadpool(part.open, "wb")
    total = 0
    ok = False
    try:
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                return JSONResponse({"code": "too_large", "message": "Body exceeds the signed size."},
                                    status_code=413, headers=headers)
            if chunk:
                await run_in_threadpool(fh.write, chunk)
        ok = True
    except ClientDisconnect:
        return JSONResponse({"code": "interrupted", "message": "Upload interrupted."}, status_code=400,
                            headers=headers)
    finally:
        await run_in_threadpool(fh.close)
        if ok:
            os.replace(part, path)
        else:
            part.unlink(missing_ok=True)
    return Response(status_code=200, headers={**headers, "ETag": '"local"'})


@router.api_route("/media/blob/{token}", methods=["GET", "HEAD"], include_in_schema=False)
def blob_get(token: str, request: Request, ctx: AppContext = Depends(get_ctx)):
    store = _local(ctx)
    try:
        claims = store.verify_token(token, "GET")
    except (PermissionError, ValueError, KeyError):
        return JSONResponse({"code": "signature_invalid", "message": "Link is invalid or expired."}, status_code=403)
    path = store.open_file(claims["k"])
    if not path.is_file():
        raise NotFound("File")
    # FileResponse implements Range/206 for seeking in the video player.
    return FileResponse(path, media_type=claims.get("ct") or "application/octet-stream",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                                 **_cors(ctx, request)})
