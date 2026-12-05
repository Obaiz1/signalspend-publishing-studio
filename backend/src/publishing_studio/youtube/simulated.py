"""Demo-mode YouTube simulator. SIMULATED — no real YouTube publishing.

It implements the same contract as the Google adapter, persists its "remote" state in PostgreSQL so the
API and worker agree across restarts, and can inject provider faults (retry, network drop, lost final
response, quota, processing failure, thumbnail rejection) to demonstrate recovery paths honestly.
IDs are prefixed ``SIM-`` and never look like real YouTube IDs; there is no public URL.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy.orm import Session, sessionmaker

from ..clock import Clock
from ..db import session_scope
from ..models import SimRemoteVideo, SimUploadSession
from .provider import (
    SCOPE_FORCE_SSL,
    ChannelInfo,
    ProviderError,
    RemoteVideo,
    TokenSet,
    UploadInterrupted,
    UploadMetadata,
    UploadStatus,
)

DEMO_CHANNELS = {
    "product-lab": "Demo Product Lab",
    "studio-two": "Demo Studio Two",
}
# YouTube confirms resumable uploads in multiples of 256 KiB (except the final chunk).
RESUMABLE_BLOCK = 256 * 1024

FAULTS = {
    "transient_once": "Temporary 503 on the first chunk (retried automatically)",
    "network_drop": "Connection drops mid-upload (resumed from the confirmed offset)",
    "lost_final_response": "Final response lost (reconciled via the upload session, no duplicate)",
    "ambiguous_final": "Final response lost and session expired (held for review, no blind re-upload)",
    "quota_exceeded": "Upload quota exhausted (waits for quota reset)",
    "invalid_metadata": "Provider rejects metadata (permanent failure)",
    "processing_failed": "Provider processing fails (failed with reason)",
    "thumbnail_rejected": "Custom thumbnail refused (release blocked until you decide)",
}
_KEY_RE = re.compile(r"^[a-z0-9-]{1,32}$")


def _not_found() -> ProviderError:
    return ProviderError("not_found", "videoNotFound", "YouTube could not find the resource.", http_status=404)


class SimulatedYouTube:
    mode = "demo"

    def __init__(self, factory: sessionmaker[Session], clock: Clock, public_origin: str,
                 processing_seconds: float = 20.0):
        self._factory = factory
        self._clock = clock
        self._origin = public_origin.rstrip("/")
        self.processing_seconds = processing_seconds

    # ------------------------------------------------------------------------------------ OAuth
    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        # A local, clearly-labelled consent screen stands in for accounts.google.com.
        return f"{self._origin}/channels/demo-consent?{urlencode({'state': state, 'cc': code_challenge[:12]})}"

    def _tokens(self, key: str, *, refresh: bool = True, scopes: list[str] | None = None) -> TokenSet:
        return TokenSet(
            access_token=f"sim-at.{key}.{secrets.token_hex(8)}",
            refresh_token=f"sim-rt.{key}.{secrets.token_hex(8)}" if refresh else None,
            expires_at=self._clock.now() + timedelta(hours=1),
            scopes=scopes if scopes is not None else [SCOPE_FORCE_SSL],
        )

    def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        parts = code.split(".")
        if len(parts) != 3 or parts[0] != "sim-code" or not code_verifier:
            raise ProviderError("permanent", "invalid_grant", "The authorization code is invalid.")
        key = parts[1]
        if key == "partial":
            return self._tokens("product-lab", scopes=["https://www.googleapis.com/auth/youtube.readonly"])
        if key == "norefresh":
            return self._tokens("product-lab", refresh=False)
        if key not in DEMO_CHANNELS:
            raise ProviderError("permanent", "invalid_grant", "Unknown demo channel.")
        return self._tokens(key)

    def refresh(self, refresh_token: str) -> TokenSet:
        if refresh_token.startswith("sim-revoked"):
            raise ProviderError("auth", "invalid_grant", "Google rejected the stored authorization.")
        parts = refresh_token.split(".")
        if len(parts) != 3 or parts[0] != "sim-rt" or parts[1] not in DEMO_CHANNELS:
            raise ProviderError("auth", "invalid_grant", "Google rejected the stored authorization.")
        tokens = self._tokens(parts[1])
        tokens.refresh_token = None  # like Google: refresh responses usually omit the refresh token
        return tokens

    def revoke(self, token: str) -> None:
        return None

    def _channel_key(self, access_token: str) -> str:
        parts = access_token.split(".")
        if len(parts) != 3 or parts[0] != "sim-at" or not _KEY_RE.match(parts[1]):
            raise ProviderError("auth", "unauthorized", "The access token was rejected.", http_status=401)
        return parts[1]

    def list_my_channels(self, access_token: str) -> list[ChannelInfo]:
        key = self._channel_key(access_token)
        if key not in DEMO_CHANNELS:
            return []
        return [ChannelInfo(id=f"SIM-CH-{key}", title=f"{DEMO_CHANNELS[key]} (simulated)", handle=f"@sim-{key}")]

    # ------------------------------------------------------------------------------ uploads
    def start_upload(self, access_token: str, meta: UploadMetadata, total: int, mime: str) -> str:
        key = self._channel_key(access_token)
        now = self._clock.now()
        with session_scope(self._factory) as db:
            if meta.demo_fault == "quota_exceeded":
                marker = "simq_" + hashlib.sha256((meta.fault_key or meta.title).encode()).hexdigest()[:32]
                if db.get(SimUploadSession, marker) is None:
                    db.add(SimUploadSession(
                        id=marker, channel_id=f"SIM-CH-{key}", metadata_json={}, total=0,
                        fault="quota_exceeded", fault_fired=True, created_at=now,
                        expires_at=now + timedelta(days=7),
                    ))
                    db.commit()
                    raise ProviderError("quota", "uploadLimitExceeded", "YouTube quota or rate limit reached.",
                                        http_status=403)
            if meta.demo_fault == "invalid_metadata":
                raise ProviderError("permanent", "invalidTitle", "YouTube rejected the request.", http_status=400)
            sid = "simup_" + secrets.token_hex(8)
            db.add(SimUploadSession(
                id=sid, channel_id=f"SIM-CH-{key}",
                metadata_json={
                    "title": meta.title, "description": meta.description, "tags": meta.tags,
                    "category_id": meta.category_id, "made_for_kids": meta.made_for_kids,
                    "contains_synthetic_media": meta.contains_synthetic_media,
                    "privacy_status": meta.privacy_status, "mime": mime,
                },
                total=total, received=0, hash_state="", fault=meta.demo_fault, created_at=now,
                expires_at=now + timedelta(days=7),
            ))
        return f"sim-session://{sid}"

    def _session(self, db: Session, session: str) -> SimUploadSession:
        sid = session.removeprefix("sim-session://")
        row = db.get(SimUploadSession, sid, with_for_update=True)
        if row is None or row.expires_at <= self._clock.now():
            raise ProviderError("session_gone", "session_expired", "The resumable upload session expired.",
                                http_status=404)
        return row

    def _finish(self, db: Session, row: SimUploadSession) -> str:
        now = self._clock.now()
        vid = "SIM-" + secrets.token_hex(5).upper()
        meta = row.metadata_json
        db.add(SimRemoteVideo(
            id=vid, channel_id=row.channel_id, title=meta["title"], description=meta["description"],
            tags=meta["tags"], category_id=meta["category_id"], privacy_status="private", publish_at=None,
            made_for_kids=meta["made_for_kids"], contains_synthetic_media=meta["contains_synthetic_media"],
            upload_status="uploaded",
            processing_status="processing",
            processing_ready_at=now + timedelta(seconds=self.processing_seconds),
            thumbnail_set=False, size_bytes=row.total, sha256=row.hash_state, fault=row.fault, created_at=now,
        ))
        row.video_id = vid
        return vid

    def upload_chunk(self, access_token: str, session: str, data: bytes, offset: int, total: int) -> UploadStatus:
        self._channel_key(access_token)
        interrupt = False
        with session_scope(self._factory) as db:
            row = self._session(db, session)
            if row.video_id:
                return UploadStatus(True, row.total, row.video_id)
            if offset != row.received:
                # Real servers answer 308 with the confirmed range; mimic that.
                return UploadStatus(False, row.received)
            if row.fault == "transient_once" and not row.fault_fired:
                row.fault_fired = True
                db.commit()
                raise ProviderError("transient", "http_503", "YouTube had a temporary server error.",
                                    http_status=503, retry_after=1)
            if row.fault == "network_drop" and not row.fault_fired:
                # The connection drops part-way through this request (final or not). Like YouTube, only whole
                # 256 KiB blocks that arrived before the drop are kept; the client must ask for the confirmed range
                # and resume from there. For a small file that is offset 0.
                row.fault_fired = True
                interrupt = True
                data = data[: (len(data) // 2) // RESUMABLE_BLOCK * RESUMABLE_BLOCK]
            if data:
                chunk_hash = hashlib.sha256(data).hexdigest()
                row.hash_state = hashlib.sha256((row.hash_state + chunk_hash).encode()).hexdigest()
            row.received += len(data)
            final = row.received >= row.total
            vid = None
            if final:
                vid = self._finish(db, row)
                if row.fault in {"lost_final_response", "ambiguous_final"} and not row.fault_fired:
                    row.fault_fired = True
                    interrupt = True
                    if row.fault == "ambiguous_final":
                        row.expires_at = self._clock.now()  # the session can no longer be queried
            received = row.received
        if interrupt:
            raise UploadInterrupted("simulated connection drop")
        return UploadStatus(final, received, vid)

    def query_upload(self, access_token: str, session: str, total: int) -> UploadStatus:
        self._channel_key(access_token)
        with session_scope(self._factory) as db:
            row = self._session(db, session)
            if row.video_id:
                return UploadStatus(True, row.total, row.video_id)
            return UploadStatus(False, row.received)

    # ------------------------------------------------------------------------------- videos
    def _remote(self, row: SimRemoteVideo) -> RemoteVideo:
        now = self._clock.now()
        if row.processing_status == "processing" and row.processing_ready_at <= now:
            if row.fault == "processing_failed":
                row.processing_status, row.upload_status = "failed", "failed"
            else:
                row.processing_status, row.upload_status = "succeeded", "processed"
        if row.privacy_status == "private" and row.publish_at and row.publish_at <= now:
            row.privacy_status, row.publish_at = "public", None
        return RemoteVideo(
            id=row.id, privacy_status=row.privacy_status, publish_at=row.publish_at,
            upload_status=row.upload_status, processing_status=row.processing_status,
            failure_reason="simulated processing failure" if row.processing_status == "failed" else None,
            title=row.title,
            raw_status={"privacyStatus": row.privacy_status, "embeddable": True, "publicStatsViewable": True,
                        "selfDeclaredMadeForKids": row.made_for_kids},
            raw_snippet={"title": row.title, "description": row.description, "tags": row.tags,
                         "categoryId": row.category_id},
        )

    def _owned(self, db: Session, access_token: str, video_id: str) -> SimRemoteVideo | None:
        key = self._channel_key(access_token)
        row = db.get(SimRemoteVideo, video_id, with_for_update=True)
        if row is None or row.channel_id != f"SIM-CH-{key}":
            return None
        return row

    def get_video(self, access_token: str, video_id: str) -> RemoteVideo | None:
        with session_scope(self._factory) as db:
            row = self._owned(db, access_token, video_id)
            return self._remote(row) if row else None

    def update_status(
        self, access_token: str, video: RemoteVideo, *, privacy: str, publish_at: datetime | None
    ) -> RemoteVideo:
        with session_scope(self._factory) as db:
            row = self._owned(db, access_token, video.id)
            if row is None:
                raise _not_found()
            self._remote(row)
            if publish_at is not None:
                if privacy != "private":
                    raise ProviderError("permanent", "invalidPublishAt", "publishAt requires private.", http_status=400)
                if row.privacy_status == "public":
                    raise ProviderError("permanent", "invalidVideoMetadata",
                                        "publishAt can only be set on never-published videos.", http_status=400)
            row.privacy_status = privacy
            row.publish_at = publish_at
            return self._remote(row)

    def update_snippet(self, access_token: str, video: RemoteVideo, meta: UploadMetadata) -> RemoteVideo:
        with session_scope(self._factory) as db:
            row = self._owned(db, access_token, video.id)
            if row is None:
                raise _not_found()
            row.title, row.description, row.tags, row.category_id = (
                meta.title, meta.description, meta.tags, meta.category_id)
            return self._remote(row)

    def set_thumbnail(self, access_token: str, video_id: str, data: bytes, mime: str) -> None:
        with session_scope(self._factory) as db:
            row = self._owned(db, access_token, video_id)
            if row is None:
                raise _not_found()
            if row.fault == "thumbnail_rejected":
                raise ProviderError("forbidden", "forbidden",
                                    "This channel is not allowed to set custom thumbnails.", http_status=403)
            row.thumbnail_set = True

    def public_url(self, video_id: str) -> str | None:
        return None  # simulated videos have no YouTube URL
