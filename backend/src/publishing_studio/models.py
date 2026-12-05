"""ORM models. Every tenant resource carries ``user_id``; services always filter by it.

Composite foreign keys ``(id, user_id)`` make it impossible for a schedule or asset row to point at
another user's project, video or channel even if a service forgot to check.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

TS = DateTime(timezone=True)


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(320))
    normalized_email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(String(80))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Karachi")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    disabled_at: Mapped[datetime | None] = mapped_column(TS)
    deletion_requested_at: Mapped[datetime | None] = mapped_column(TS)


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    last_seen_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)


class OAuthState(Base):
    __tablename__ = "oauth_states"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"))
    code_verifier_enc: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(String(16))  # connect | reconnect
    connection_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    consumed_at: Mapped[datetime | None] = mapped_column(TS)


class YouTubeConnection(Base):
    __tablename__ = "youtube_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "channel_id", name="uq_connection_user_channel"),
        UniqueConstraint("id", "user_id", name="uq_connection_id_user"),
        CheckConstraint("status in ('active','reconnect_required','disconnected')", name="ck_conn_status"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(8))  # demo | live
    channel_id: Mapped[str] = mapped_column(String(64))
    channel_title: Mapped[str] = mapped_column(String(200))
    channel_handle: Mapped[str | None] = mapped_column(String(120))
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[datetime | None] = mapped_column(TS)
    key_version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24), default="active")
    last_verified_at: Mapped[datetime | None] = mapped_column(TS)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    disconnected_at: Mapped[datetime | None] = mapped_column(TS)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("id", "user_id", name="uq_project_id_user"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    brand: Mapped[str] = mapped_column(String(120), default="")
    category: Mapped[str] = mapped_column(String(80), default="")
    price_text: Mapped[str] = mapped_column(String(60), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    features: Mapped[list[str]] = mapped_column(JSONB, default=list)
    target_audience: Mapped[str] = mapped_column(String(300), default="")
    keywords: Mapped[list[str]] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(TS)


class MediaAsset(Base):
    __tablename__ = "media_assets"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_asset_id_user"),
        ForeignKeyConstraint(
            ["project_id", "user_id"], ["projects.id", "projects.user_id"], ondelete="CASCADE",
            name="fk_asset_project_owner",
        ),
        CheckConstraint("kind in ('image','video','thumbnail')", name="ck_asset_kind"),
        CheckConstraint(
            "state in ('pending_upload','verifying','ready','rejected','deleted')", name="ck_asset_state"
        ),
        Index("ix_asset_project", "project_id", "kind", "sort_order"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(16))
    angle: Mapped[str | None] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(120), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    original_filename: Mapped[str] = mapped_column(String(200), default="")
    declared_mime: Mapped[str] = mapped_column(String(64))
    mime: Mapped[str | None] = mapped_column(String(64))
    declared_size: Mapped[int] = mapped_column(BigInteger)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    video_codec: Mapped[str | None] = mapped_column(String(32))
    audio_codec: Mapped[str | None] = mapped_column(String(32))
    staging_key: Mapped[str | None] = mapped_column(String(400))
    storage_key: Mapped[str | None] = mapped_column(String(400), unique=True)
    state: Mapped[str] = mapped_column(String(20), default="pending_upload")
    reject_reason: Mapped[str | None] = mapped_column(String(300))
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    verified_at: Mapped[datetime | None] = mapped_column(TS)
    deleted_at: Mapped[datetime | None] = mapped_column(TS)


class UploadIntent(Base):
    __tablename__ = "upload_intents"
    __table_args__ = (
        CheckConstraint("state in ('open','completed','aborted','expired')", name="ck_intent_state"),
        Index("ix_intent_open", "state", "expires_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("media_assets.id", ondelete="CASCADE"), unique=True)
    expected_size: Mapped[int] = mapped_column(BigInteger)
    expected_mime: Mapped[str] = mapped_column(String(64))
    staging_key: Mapped[str] = mapped_column(String(400))
    reserved_bytes: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    completed_at: Mapped[datetime | None] = mapped_column(TS)


class Schedule(Base):
    __tablename__ = "schedules"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_schedule_idempotency"),
        UniqueConstraint("id", "user_id", name="uq_schedule_id_user"),
        ForeignKeyConstraint(["project_id", "user_id"], ["projects.id", "projects.user_id"],
                             name="fk_schedule_project_owner"),
        ForeignKeyConstraint(["video_id", "user_id"], ["media_assets.id", "media_assets.user_id"],
                             name="fk_schedule_video_owner"),
        ForeignKeyConstraint(["thumbnail_id", "user_id"], ["media_assets.id", "media_assets.user_id"],
                             name="fk_schedule_thumb_owner"),
        ForeignKeyConstraint(["connection_id", "user_id"],
                             ["youtube_connections.id", "youtube_connections.user_id"],
                             name="fk_schedule_connection_owner"),
        CheckConstraint("target_visibility in ('private','unlisted','public')", name="ck_sched_visibility"),
        CheckConstraint("release_strategy in ('upload_at_time','publish_at_time')", name="ck_sched_strategy"),
        CheckConstraint(
            "release_strategy = 'upload_at_time' or target_visibility = 'public'",
            name="ck_publish_at_public_only",
        ),
        Index("ix_schedule_user_time", "user_id", "scheduled_at_utc"),
        Index("ix_schedule_user_state", "user_id", "state"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    video_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    thumbnail_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    connection_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    mode: Mapped[str] = mapped_column(String(8))  # demo | live — frozen at creation
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    category_id: Mapped[str] = mapped_column(String(4), default="22")
    default_language: Mapped[str | None] = mapped_column(String(16))
    made_for_kids: Mapped[bool] = mapped_column(Boolean)
    contains_synthetic_media: Mapped[bool] = mapped_column(Boolean, default=False)
    target_visibility: Mapped[str] = mapped_column(String(10))
    release_strategy: Mapped[str] = mapped_column(String(20))
    timezone: Mapped[str] = mapped_column(String(64))
    local_time_text: Mapped[str] = mapped_column(String(32))
    scheduled_at_utc: Mapped[datetime] = mapped_column(TS)
    upload_after_utc: Mapped[datetime] = mapped_column(TS)
    state: Mapped[str] = mapped_column(String(24))
    current_stage: Mapped[str | None] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer, default=1)
    idempotency_key: Mapped[str] = mapped_column(String(80))
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    repeat_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    demo_fault: Mapped[str | None] = mapped_column(String(32))
    provider_video_id: Mapped[str | None] = mapped_column(String(64))
    observed_privacy: Mapped[str | None] = mapped_column(String(16))
    observed_publish_at: Mapped[datetime | None] = mapped_column(TS)
    observed_upload_status: Mapped[str | None] = mapped_column(String(24))
    observed_processing_status: Mapped[str | None] = mapped_column(String(24))
    observed_at: Mapped[datetime | None] = mapped_column(TS)
    thumbnail_status: Mapped[str] = mapped_column(String(20), default="none")
    upload_started_at: Mapped[datetime | None] = mapped_column(TS)
    uploaded_at: Mapped[datetime | None] = mapped_column(TS)
    remote_scheduled_at: Mapped[datetime | None] = mapped_column(TS)
    verified_visible_at: Mapped[datetime | None] = mapped_column(TS)
    completed_at: Mapped[datetime | None] = mapped_column(TS)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(TS)
    cancelled_at: Mapped[datetime | None] = mapped_column(TS)
    pending_changes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    review_reason: Mapped[str | None] = mapped_column(String(64))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_error_message: Mapped[str | None] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(TS)


class PublishJob(Base):
    __tablename__ = "publish_jobs"
    __table_args__ = (
        CheckConstraint(
            "state in ('queued','running','succeeded','failed','cancelled','blocked')", name="ck_job_state"
        ),
        CheckConstraint(
            "job_type in ('publish','verify_media','account_cleanup','storage_cleanup')", name="ck_job_type"
        ),
        Index("ix_job_due", "state", "run_after"),
        Index("ix_job_lease", "lease_until"),
        Index(
            "uq_job_publish_per_schedule", "schedule_id", unique=True,
            postgresql_where=text("job_type = 'publish'"),
        ),
        Index(
            "uq_job_verify_active_asset", "asset_id", unique=True,
            postgresql_where=text("job_type = 'verify_media' and state in ('queued','running')"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schedules.id", ondelete="CASCADE"))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_assets.id", ondelete="CASCADE"))
    job_type: Mapped[str] = mapped_column(String(24))
    stage: Mapped[str] = mapped_column(String(24))
    state: Mapped[str] = mapped_column(String(16), default="queued")
    run_after: Mapped[datetime] = mapped_column(TS)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    stage_attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(TS)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    generation: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(80))
    resumable_uri_enc: Mapped[str | None] = mapped_column(Text)
    resumable_total: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_offset: Mapped[int] = mapped_column(BigInteger, default=0)
    final_chunk_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class PublishAttempt(Base):
    __tablename__ = "publish_attempts"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("publish_jobs.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(24))
    worker_id: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    outcome: Mapped[str | None] = mapped_column(String(16))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(400))
    http_status: Mapped[int | None] = mapped_column(Integer)
    bytes_confirmed: Mapped[int | None] = mapped_column(BigInteger)


class ActivityEvent(Base):
    __tablename__ = "activity_events"
    __table_args__ = (Index("ix_activity_user_time", "user_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    resource_type: Mapped[str] = mapped_column(String(24))
    resource_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    event_type: Mapped[str] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(TS)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeat"
    worker_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(TS)
    last_seen_at: Mapped[datetime] = mapped_column(TS)
    version: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(8))
    jobs_processed: Mapped[int] = mapped_column(Integer, default=0)
    stopped_at: Mapped[datetime | None] = mapped_column(TS)


# ---------------------------------------------------------- demo media for serverless hosting
class BlobObject(Base):
    """A demo media object when ``P4_STORAGE_BACKEND=database`` (see ``media.storage.DatabaseStorage``).
    The bytes are in ``blob_parts``."""

    __tablename__ = "blob_objects"
    key: Mapped[str] = mapped_column(String(400), primary_key=True)
    content_type: Mapped[str] = mapped_column(String(64), server_default="")
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class BlobPart(Base):
    """Up to 4,000,000 bytes of a ``BlobObject``, starting at ``offset_bytes``."""

    __tablename__ = "blob_parts"
    key: Mapped[str] = mapped_column(String(400), ForeignKey("blob_objects.key", ondelete="CASCADE"),
                                     primary_key=True)
    offset_bytes: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)


# ------------------------------------------------------------------------------ shared rate limits
class RateLimitHit(Base):
    """One counted attempt. ``key_hash`` is SHA-256 of the limiter key (keys can contain an email address)."""

    __tablename__ = "rate_limit_hits"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(TS)


# ---------------------------------------------------------------- simulated provider (demo only)
class SimRemoteVideo(Base):
    """State of a *simulated* YouTube video in demo mode. Never shown as a real YouTube link."""

    __tablename__ = "sim_remote_videos"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    channel_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    category_id: Mapped[str] = mapped_column(String(4))
    privacy_status: Mapped[str] = mapped_column(String(10))
    publish_at: Mapped[datetime | None] = mapped_column(TS)
    made_for_kids: Mapped[bool] = mapped_column(Boolean)
    contains_synthetic_media: Mapped[bool] = mapped_column(Boolean, default=False)
    upload_status: Mapped[str] = mapped_column(String(16))
    processing_status: Mapped[str] = mapped_column(String(16))
    processing_ready_at: Mapped[datetime] = mapped_column(TS)
    thumbnail_set: Mapped[bool] = mapped_column(Boolean, default=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    fault: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(TS)


class SimUploadSession(Base):
    __tablename__ = "sim_upload_sessions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    channel_id: Mapped[str] = mapped_column(String(64))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    total: Mapped[int] = mapped_column(BigInteger)
    received: Mapped[int] = mapped_column(BigInteger, default=0)
    hash_state: Mapped[str] = mapped_column(Text, default="")
    video_id: Mapped[str | None] = mapped_column(String(40))
    fault: Mapped[str | None] = mapped_column(String(32))
    fault_fired: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
