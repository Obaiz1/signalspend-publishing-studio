"""Upload intents, quota reservation, post-upload verification and immutable finalisation."""

from __future__ import annotations

import logging
import re
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .. import activity
from ..context import AppContext
from ..errors import Conflict, Invalid, NotFound
from ..models import MediaAsset, Project, PublishJob, Schedule, UploadIntent, User
from .storage import LocalStorage, StorageError
from .verify import EXTENSIONS, IMAGE_MIMES, THUMBNAIL_MIMES, VIDEO_MIMES, VerificationError, verify_file

log = logging.getLogger("publishing_studio.media")

ANGLES = ("front", "back", "left", "right", "top", "detail", "in-use", "other")
COUNTED_STATES = ("pending_upload", "verifying", "ready")
ACTIVE_SCHEDULE_STATES = (
    "draft", "scheduled", "uploading", "processing", "ready_remote", "armed", "retry_wait",
    "needs_reconnect", "needs_review", "cancel_requested",
)
GLOBAL_LOCK_KEY = 4_004_004  # pg_advisory_xact_lock key guarding the deployment-wide byte guardrail


def kind_limits(ctx: AppContext, kind: str) -> tuple[set[str], int]:
    s = ctx.settings
    return {
        "image": (IMAGE_MIMES, s.max_image_bytes),
        "thumbnail": (THUMBNAIL_MIMES, s.max_thumbnail_bytes),
        "video": (VIDEO_MIMES, s.max_video_bytes),
    }[kind]


def safe_filename(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    return (name or "file")[:120]


def owned_project(db: Session, user_id: uuid.UUID, project_id: uuid.UUID, *, lock: bool = False) -> Project:
    stmt = select(Project).where(Project.id == project_id, Project.user_id == user_id, Project.archived_at.is_(None))
    if lock:
        stmt = stmt.with_for_update()
    project = db.scalar(stmt)
    if not project:
        raise NotFound("Project")
    return project


def owned_asset(db: Session, user_id: uuid.UUID, asset_id: uuid.UUID, *, lock: bool = False) -> MediaAsset:
    stmt = select(MediaAsset).where(
        MediaAsset.id == asset_id, MediaAsset.user_id == user_id, MediaAsset.state != "deleted"
    )
    if lock:
        stmt = stmt.with_for_update()
    asset = db.scalar(stmt)
    if not asset:
        raise NotFound("Media")
    return asset


def usage_bytes(db: Session, user_id: uuid.UUID | None = None) -> int:
    stmt = select(func.coalesce(func.sum(func.coalesce(MediaAsset.size_bytes, MediaAsset.declared_size)), 0)).where(
        MediaAsset.state.in_(COUNTED_STATES)
    )
    if user_id is not None:
        stmt = stmt.where(MediaAsset.user_id == user_id)
    return int(db.scalar(stmt) or 0)


def _storage_label(ctx: AppContext) -> str:
    if not ctx.settings.is_demo:
        return "Cloudflare R2 (private)"
    if ctx.settings.storage_backend == "database":
        return "Hosted demo database (not Cloudflare R2)"
    return "Local demo storage (not Cloudflare R2)"


def usage_summary(ctx: AppContext, db: Session, user_id: uuid.UUID) -> dict:
    rows = db.execute(
        select(MediaAsset.kind, MediaAsset.state, func.count(),
               func.coalesce(func.sum(func.coalesce(MediaAsset.size_bytes, MediaAsset.declared_size)), 0))
        .where(MediaAsset.user_id == user_id, MediaAsset.state.in_(COUNTED_STATES))
        .group_by(MediaAsset.kind, MediaAsset.state)
    ).all()
    counts: dict[str, int] = {"image": 0, "video": 0, "thumbnail": 0}
    used = pending = 0
    for kind, state, count, total in rows:
        counts[kind] += count
        if state == "ready":
            used += int(total)
        else:
            pending += int(total)
    return {
        "used_bytes": used,
        "pending_bytes": pending,
        "limit_bytes": ctx.settings.max_account_bytes,
        "counts": counts,
        "limits": {
            "video_bytes": ctx.settings.max_video_bytes,
            "image_bytes": ctx.settings.max_image_bytes,
            "thumbnail_bytes": ctx.settings.max_thumbnail_bytes,
            "images_per_project": ctx.settings.max_images_per_project,
        },
        "storage": _storage_label(ctx),
    }


def init_upload(
    ctx: AppContext, db: Session, user_id: uuid.UUID, *, project_id: uuid.UUID, kind: str, filename: str,
    mime: str, size: int, angle: str | None, label: str,
) -> tuple[MediaAsset, UploadIntent, dict]:
    allowed, max_bytes = kind_limits(ctx, kind)
    errors: dict[str, str] = {}
    if mime not in allowed:
        errors["mime"] = f"{mime} is not accepted for a {kind}. Allowed: {', '.join(sorted(allowed))}."
    if size <= 0:
        errors["size"] = "The file is empty."
    elif size > max_bytes:
        errors["size"] = f"Files of this type are limited to {max_bytes // (1024 * 1024)} MiB."
    if kind == "image" and angle not in ANGLES:
        errors["angle"] = "Choose the angle this image shows."
    if errors:
        raise Invalid("The file cannot be uploaded.", field_errors=errors)
    now = ctx.clock.now()
    # Serialise reservations per user (row lock) and deployment-wide (advisory lock).
    db.execute(select(User.id).where(User.id == user_id).with_for_update())
    db.execute(text("select pg_advisory_xact_lock(:k)"), {"k": GLOBAL_LOCK_KEY})
    project = owned_project(db, user_id, project_id, lock=True)
    if kind == "image":
        images = db.scalar(select(func.count()).select_from(MediaAsset).where(
            MediaAsset.project_id == project.id, MediaAsset.kind == "image", MediaAsset.state.in_(COUNTED_STATES)))
        if images >= ctx.settings.max_images_per_project:
            raise Conflict(f"A project can hold up to {ctx.settings.max_images_per_project} images. "
                           "Remove one before adding another.", code="image_limit")
    if usage_bytes(db, user_id) + size > ctx.settings.max_account_bytes:
        raise Conflict("This upload would exceed your storage allowance. Delete unused media first.",
                       code="quota_exceeded")
    if usage_bytes(db) + size > ctx.settings.max_total_bytes:
        raise Conflict("The deployment's storage guardrail is reached. Try again later.", code="storage_guardrail")
    next_order = db.scalar(select(func.coalesce(func.max(MediaAsset.sort_order), -1) + 1).where(
        MediaAsset.project_id == project.id, MediaAsset.kind == kind))
    asset_id, intent_id = uuid.uuid4(), uuid.uuid4()
    ext = EXTENSIONS[mime]
    staging_key = f"staging/users/{user_id}/projects/{project.id}/{asset_id}/{intent_id}.{ext}"
    asset = MediaAsset(
        id=asset_id, user_id=user_id, project_id=project.id, kind=kind, angle=angle if kind == "image" else None,
        label=label.strip()[:120], sort_order=next_order or 0, original_filename=safe_filename(filename),
        declared_mime=mime, declared_size=size, staging_key=staging_key, state="pending_upload", created_at=now,
    )
    intent = UploadIntent(
        id=intent_id, user_id=user_id, asset_id=asset_id, expected_size=size, expected_mime=mime,
        staging_key=staging_key, reserved_bytes=size, state="open", created_at=now,
        expires_at=now + timedelta(minutes=ctx.settings.upload_intent_minutes),
    )
    db.add(asset)
    db.flush()
    db.add(intent)
    signed = ctx.storage.presign_put(staging_key, mime, size, ctx.settings.signed_url_seconds)
    project.updated_at = now
    db.commit()
    upload = {"url": signed.url, "method": signed.method, "headers": signed.headers}
    if signed.part_size and size > signed.part_size:
        upload["part_size"] = signed.part_size  # PUT the file in parts, each with Content-Range
    return asset, intent, upload


def _intent(db: Session, asset: MediaAsset, *, lock: bool = True) -> UploadIntent | None:
    stmt = select(UploadIntent).where(UploadIntent.asset_id == asset.id)
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def reject(ctx: AppContext, db: Session, asset: MediaAsset, reason: str) -> None:
    asset.state = "rejected"
    asset.reject_reason = reason[:300]
    intent = _intent(db, asset)
    if intent and intent.state == "open":
        intent.state = "completed"
        intent.completed_at = ctx.clock.now()
    if asset.staging_key:
        try:
            ctx.storage.delete(asset.staging_key)
        except StorageError:
            log.warning("staging cleanup deferred for asset=%s", asset.id)
    activity.record(db, user_id=asset.user_id, resource_type="media", resource_id=asset.id,
                    event_type="media.rejected", at=ctx.clock.now(), reason=reason, kind=asset.kind)


def complete_upload(ctx: AppContext, db: Session, user_id: uuid.UUID, asset_id: uuid.UUID) -> MediaAsset:
    asset = owned_asset(db, user_id, asset_id, lock=True)
    if asset.state in {"verifying", "ready"}:
        return asset  # idempotent
    if asset.state != "pending_upload":
        raise Conflict("This upload was already closed. Start a new upload.", code="upload_closed")
    intent = _intent(db, asset)
    now = ctx.clock.now()
    if intent is None or intent.state != "open" or intent.expires_at <= now:
        reject(ctx, db, asset, "The upload window expired before it was completed.")
        db.commit()
        raise Conflict("The upload window expired. Please upload the file again.", code="upload_expired")
    info = ctx.storage.head(asset.staging_key)
    if info is None:
        raise Conflict("The file has not arrived in storage yet. Retry the upload.", code="upload_missing")
    if info.size != intent.expected_size:
        reject(ctx, db, asset, f"Uploaded size {info.size} bytes differs from the declared {intent.expected_size}.")
        db.commit()
        raise Invalid("The uploaded file size does not match what was declared.", code="size_mismatch")
    asset.size_bytes = info.size
    if asset.kind == "video" and ctx.settings.inline_video_verify:
        # Serverless hosting: there is no always-on worker, so small videos are checked right away.
        activity.record(db, user_id=user_id, resource_type="media", resource_id=asset.id,
                        event_type="media.uploaded", at=now, kind="video", bytes=info.size)
    elif asset.kind == "video":
        asset.state = "verifying"
        db.add(PublishJob(user_id=user_id, asset_id=asset.id, job_type="verify_media", stage="verify",
                          state="queued", run_after=now))
        activity.record(db, user_id=user_id, resource_type="media", resource_id=asset.id,
                        event_type="media.uploaded", at=now, kind="video", bytes=info.size)
        db.commit()
        return asset
    verify_and_finalize(ctx, db, asset)
    db.commit()
    if asset.state == "rejected":
        raise Invalid(asset.reject_reason or "The file was rejected.", code="verification_failed")
    return asset


def verify_and_finalize(ctx: AppContext, db: Session, asset: MediaAsset) -> None:
    """Download the staged object to a bounded temp file, verify it, then copy it to an immutable final key
    that no signed PUT was ever issued for. Leaves the asset ``ready`` or ``rejected``."""
    _, max_bytes = kind_limits(ctx, asset.kind)
    tmpdir = Path(ctx.settings.data_dir) / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    try:
        if isinstance(ctx.storage, LocalStorage):
            facts = verify_file(ctx.storage.open_file(asset.staging_key), kind=asset.kind,
                                declared_mime=asset.declared_mime, max_bytes=max_bytes)
        else:
            with tempfile.NamedTemporaryFile(dir=tmpdir, suffix=".bin", delete=False) as fh:
                tmp_path = Path(fh.name)
                try:
                    ctx.storage.download_to(asset.staging_key, fh, max_bytes)
                except OverflowError:
                    raise VerificationError("The file is larger than the allowed limit.") from None
            try:
                facts = verify_file(tmp_path, kind=asset.kind, declared_mime=asset.declared_mime, max_bytes=max_bytes)
            finally:
                tmp_path.unlink(missing_ok=True)
    except VerificationError as exc:
        reject(ctx, db, asset, str(exc))
        return
    ext = EXTENSIONS[facts.mime]
    final_key = f"users/{asset.user_id}/projects/{asset.project_id}/{asset.id}/original.{ext}"
    ctx.storage.copy(asset.staging_key, final_key)
    try:
        ctx.storage.delete(asset.staging_key)
    except StorageError:
        log.warning("staging delete deferred for asset=%s", asset.id)
    now = ctx.clock.now()
    asset.storage_key = final_key
    asset.staging_key = None
    asset.mime = facts.mime
    asset.size_bytes = facts.size
    asset.sha256 = facts.sha256
    asset.width, asset.height = facts.width, facts.height
    asset.duration_ms = facts.duration_ms
    asset.video_codec, asset.audio_codec = facts.video_codec, facts.audio_codec
    asset.reject_reason = "; ".join(facts.notes)[:300] or None  # non-blocking notes
    asset.state = "ready"
    asset.verified_at = now
    intent = _intent(db, asset)
    if intent and intent.state == "open":
        intent.state = "completed"
        intent.completed_at = now
    activity.record(db, user_id=asset.user_id, resource_type="media", resource_id=asset.id,
                    event_type="media.ready", at=now, kind=asset.kind, bytes=facts.size)


def abort_upload(ctx: AppContext, db: Session, user_id: uuid.UUID, asset_id: uuid.UUID) -> None:
    asset = owned_asset(db, user_id, asset_id, lock=True)
    if asset.state != "pending_upload":
        raise Conflict("Only an unfinished upload can be aborted.", code="not_pending")
    intent = _intent(db, asset)
    if intent:
        intent.state = "aborted"
        intent.completed_at = ctx.clock.now()
    asset.state = "deleted"
    asset.deleted_at = ctx.clock.now()
    if asset.staging_key:
        try:
            ctx.storage.delete(asset.staging_key)
        except StorageError:
            db.add(PublishJob(user_id=user_id, job_type="storage_cleanup", stage="delete", state="queued",
                              run_after=ctx.clock.now(), payload={"keys": [asset.staging_key]}))
    db.commit()


def referencing_schedules(db: Session, asset: MediaAsset) -> list[Schedule]:
    return list(db.scalars(select(Schedule).where(
        Schedule.user_id == asset.user_id,
        (Schedule.video_id == asset.id) | (Schedule.thumbnail_id == asset.id),
        Schedule.deleted_at.is_(None),
    )))


def delete_asset(ctx: AppContext, db: Session, user_id: uuid.UUID, asset_id: uuid.UUID) -> None:
    asset = owned_asset(db, user_id, asset_id, lock=True)
    active = [s for s in referencing_schedules(db, asset) if s.state in ACTIVE_SCHEDULE_STATES]
    if active:
        raise Conflict(
            f"This file is used by {len(active)} active schedule(s). Cancel or finish them before deleting it.",
            code="asset_in_use",
        )
    soft_delete_asset(ctx, db, asset)
    db.commit()


def soft_delete_asset(ctx: AppContext, db: Session, asset: MediaAsset) -> None:
    now = ctx.clock.now()
    keys = [k for k in (asset.storage_key, asset.staging_key) if k]
    asset.state = "deleted"
    asset.deleted_at = now
    intent = _intent(db, asset)
    if intent and intent.state == "open":
        intent.state = "aborted"
        intent.completed_at = now
    if keys:
        # Durable: the worker deletes the objects and retries on storage failure.
        db.add(PublishJob(user_id=asset.user_id, job_type="storage_cleanup", stage="delete", state="queued",
                          run_after=now, payload={"keys": keys}))
    activity.record(db, user_id=asset.user_id, resource_type="media", resource_id=asset.id,
                    event_type="media.deleted", at=now, kind=asset.kind)


def preview(ctx: AppContext, db: Session, user_id: uuid.UUID, asset_id: uuid.UUID) -> dict:
    asset = owned_asset(db, user_id, asset_id)
    if asset.state != "ready" or not asset.storage_key:
        raise Conflict("This file is not verified yet, so it cannot be previewed.", code="not_ready")
    signed = ctx.storage.presign_get(asset.storage_key, ctx.settings.signed_url_seconds, asset.mime)
    return {"url": signed.url, "expires_at": signed.expires_at, "mime": asset.mime}
