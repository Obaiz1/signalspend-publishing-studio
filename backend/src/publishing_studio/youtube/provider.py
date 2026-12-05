"""Provider contract shared by the real Google adapter and the demo simulator."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

SCOPE_FORCE_SSL = "https://www.googleapis.com/auth/youtube.force-ssl"
SCOPE_YOUTUBE = "https://www.googleapis.com/auth/youtube"
# youtube.force-ssl authorizes channels.list(mine), videos.list(own status), videos.insert,
# videos.update and thumbnails.set (verified against the method reference pages, see docs/RESEARCH.md).
REQUIRED_SCOPES = [SCOPE_FORCE_SSL]
ACCEPTABLE_SCOPE_SETS = [{SCOPE_FORCE_SSL}, {SCOPE_YOUTUBE}]

ErrorKind = Literal["transient", "quota", "auth", "permanent", "not_found", "session_gone", "forbidden"]


class ProviderError(Exception):
    def __init__(
        self,
        kind: ErrorKind,
        code: str,
        message: str,
        *,
        http_status: int | None = None,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.kind in {"transient", "quota"}


class UploadInterrupted(Exception):
    """The connection broke mid-request: bytes may or may not have reached the provider."""


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: datetime
    scopes: list[str]


@dataclass
class ChannelInfo:
    id: str
    title: str
    handle: str | None = None


@dataclass
class UploadMetadata:
    title: str
    description: str
    tags: list[str]
    category_id: str
    default_language: str | None
    made_for_kids: bool
    contains_synthetic_media: bool
    # Every upload is staged private; visibility is changed only after verification.
    privacy_status: str = "private"
    demo_fault: str | None = None
    fault_key: str | None = None  # demo only: identifies the schedule so one-shot faults fire once


@dataclass
class UploadStatus:
    complete: bool
    confirmed: int
    video_id: str | None = None


@dataclass
class RemoteVideo:
    id: str
    privacy_status: str
    publish_at: datetime | None
    upload_status: str
    processing_status: str | None
    failure_reason: str | None = None
    title: str = ""
    raw_status: dict[str, Any] = field(default_factory=dict)
    raw_snippet: dict[str, Any] = field(default_factory=dict)

    @property
    def processed(self) -> bool:
        return self.upload_status == "processed" and self.processing_status in (None, "succeeded")

    @property
    def failed(self) -> bool:
        return self.upload_status in {"failed", "rejected", "deleted"} or self.processing_status in {
            "failed", "terminated"
        }


class YouTubeProvider(Protocol):
    mode: str

    def authorization_url(self, *, state: str, code_challenge: str) -> str: ...
    def exchange_code(self, code: str, code_verifier: str) -> TokenSet: ...
    def refresh(self, refresh_token: str) -> TokenSet: ...
    def revoke(self, token: str) -> None: ...
    def list_my_channels(self, access_token: str) -> list[ChannelInfo]: ...
    def start_upload(self, access_token: str, meta: UploadMetadata, total: int, mime: str) -> str: ...
    def upload_chunk(self, access_token: str, session: str, data: bytes, offset: int, total: int) -> UploadStatus: ...
    def query_upload(self, access_token: str, session: str, total: int) -> UploadStatus: ...
    def get_video(self, access_token: str, video_id: str) -> RemoteVideo | None: ...
    def update_status(
        self, access_token: str, video: RemoteVideo, *, privacy: str, publish_at: datetime | None
    ) -> RemoteVideo: ...
    def update_snippet(self, access_token: str, video: RemoteVideo, meta: UploadMetadata) -> RemoteVideo: ...
    def set_thumbnail(self, access_token: str, video_id: str, data: bytes, mime: str) -> None: ...
    def public_url(self, video_id: str) -> str | None: ...


def scopes_ok(granted: list[str]) -> bool:
    have = set(granted)
    return any(req <= have for req in ACCEPTABLE_SCOPE_SETS)
