"""Real Google OAuth 2.0 (web-server flow + PKCE) and YouTube Data API v3 adapter over httpx.

Notes verified against the official reference pages on 2026-12-05 (docs/RESEARCH.md):
* Since the 2026-11-02 revision, an insert that omits ``status.privacyStatus`` defaults to *public*
  for unverified projects too — we therefore ALWAYS send ``privacyStatus=private`` on insert.
* ``videos.update`` clears omitted snippet fields and resets ``status.embeddable`` /
  ``status.publicStatsViewable`` — we always merge with the current resource before updating.
* ``status.publishAt`` requires ``privacyStatus=private``; a past value publishes immediately, so the
  caller (worker) refuses past times before calling ``update_status``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from .provider import (
    REQUIRED_SCOPES,
    ChannelInfo,
    ProviderError,
    RemoteVideo,
    TokenSet,
    UploadInterrupted,
    UploadMetadata,
    UploadStatus,
)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"

QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded", "rateLimitExceeded",
                 "userRateLimitExceeded"}
AUTH_REASONS = {"authError", "invalidCredentials", "unauthorized", "insufficientPermissions",
                "youtubeSignupRequired", "forbidden"}


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _fmt_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


def classify(response: httpx.Response) -> ProviderError:
    """Map a Google error response to a ProviderError without leaking the raw body."""
    status = response.status_code
    reason = ""
    try:
        body = response.json()
        err = body.get("error")
        if isinstance(err, dict):
            errors = err.get("errors") or []
            if errors and isinstance(errors[0], dict):
                reason = str(errors[0].get("reason", ""))
            reason = reason or str(err.get("status", ""))
        elif isinstance(err, str):  # OAuth token endpoint style
            reason = err
    except (ValueError, AttributeError):
        pass
    retry_after = _retry_after(response)
    if reason == "invalid_grant":
        return ProviderError("auth", "invalid_grant", "Google rejected the stored authorization.", http_status=status)
    if reason in QUOTA_REASONS:
        kind = "quota" if reason in {"quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded"} else "transient"
        return ProviderError(kind, reason, "YouTube quota or rate limit reached.", http_status=status,
                             retry_after=retry_after)
    if status == 429:
        return ProviderError("transient", "rate_limited", "YouTube asked us to slow down.", http_status=status,
                             retry_after=retry_after)
    if status >= 500:
        return ProviderError("transient", f"http_{status}", "YouTube had a temporary server error.",
                             http_status=status, retry_after=retry_after)
    if status == 401:
        return ProviderError("auth", reason or "unauthorized", "The access token was rejected.", http_status=status)
    if status == 403:
        if reason in AUTH_REASONS:
            return ProviderError("auth", reason, "The channel authorization is missing a permission.",
                                 http_status=status)
        return ProviderError("forbidden", reason or "forbidden", "YouTube refused this operation.",
                             http_status=status)
    if status == 404:
        return ProviderError("not_found", reason or "not_found", "YouTube could not find the resource.",
                             http_status=status)
    return ProviderError("permanent", reason or f"http_{status}", "YouTube rejected the request.", http_status=status)


class GoogleYouTube:
    mode = "live"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ):
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._http = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout, connect=10.0),
            follow_redirects=False,
            headers={"User-Agent": "publishing-studio/0.1"},
        )

    # ------------------------------------------------------------------------------------ OAuth
    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        params = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": " ".join(REQUIRED_SCOPES),
            "access_type": "offline",
            "include_granted_scopes": "true",
            # select_account: explicit account/channel choice; consent: ensures a refresh token.
            "prompt": "select_account consent",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(params)}"

    def _token_request(self, data: dict[str, str]) -> TokenSet:
        try:
            response = self._http.post(TOKEN_URL, data=data, headers={"Accept": "application/json"})
        except httpx.TransportError as exc:
            raise ProviderError("transient", "network", "Could not reach Google.") from exc
        if response.status_code != 200:
            raise classify(response)
        body = response.json()
        if "access_token" not in body:
            raise ProviderError("permanent", "malformed_token_response", "Google returned no access token.")
        return TokenSet(
            access_token=body["access_token"],
            refresh_token=body.get("refresh_token"),
            expires_at=datetime.now(UTC) + timedelta(seconds=int(body.get("expires_in", 3600))),
            scopes=str(body.get("scope", "")).split(),
        )

    def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        return self._token_request({
            "code": code,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "redirect_uri": self._redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": code_verifier,
        })

    def refresh(self, refresh_token: str) -> TokenSet:
        return self._token_request({
            "refresh_token": refresh_token,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "grant_type": "refresh_token",
        })

    def revoke(self, token: str) -> None:
        try:
            response = self._http.post(REVOKE_URL, data={"token": token})
        except httpx.TransportError as exc:
            raise ProviderError("transient", "network", "Could not reach Google.") from exc
        if response.status_code not in (200, 400):  # 400 = already invalid/revoked
            raise classify(response)

    # ------------------------------------------------------------------------------ Data API
    def _api(self, method: str, url: str, access_token: str, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {access_token}", **kwargs.pop("headers", {})}
        try:
            response = self._http.request(method, url, headers=headers, **kwargs)
        except httpx.TransportError as exc:
            raise ProviderError("transient", "network", "Could not reach YouTube.") from exc
        if response.status_code >= 400:
            raise classify(response)
        return response

    def list_my_channels(self, access_token: str) -> list[ChannelInfo]:
        response = self._api("GET", f"{API}/channels", access_token, params={"part": "snippet", "mine": "true"})
        out = []
        for item in response.json().get("items", []):
            snippet = item.get("snippet", {})
            out.append(ChannelInfo(id=item["id"], title=snippet.get("title", ""), handle=snippet.get("customUrl")))
        return out

    def start_upload(self, access_token: str, meta: UploadMetadata, total: int, mime: str) -> str:
        body = {
            "snippet": {
                "title": meta.title,
                "description": meta.description,
                "tags": meta.tags,
                "categoryId": meta.category_id,
                **({"defaultLanguage": meta.default_language} if meta.default_language else {}),
            },
            "status": {
                "privacyStatus": "private",  # explicit: omitted would default to public (2026-11-02)
                "selfDeclaredMadeForKids": meta.made_for_kids,
                "containsSyntheticMedia": meta.contains_synthetic_media,
                "embeddable": True,
                "publicStatsViewable": True,
            },
        }
        response = self._api(
            "POST",
            f"{UPLOAD_API}/videos",
            access_token,
            params={"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "false"},
            content=json.dumps(body).encode(),
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(total),
                "X-Upload-Content-Type": mime,
            },
        )
        location = response.headers.get("Location")
        if not location or not location.startswith("https://"):
            raise ProviderError("transient", "no_session_uri", "YouTube did not return an upload session.")
        return location

    @staticmethod
    def _progress(response: httpx.Response, total: int) -> UploadStatus:
        if response.status_code in (200, 201):
            video_id = response.json().get("id")
            if not video_id:
                raise ProviderError("permanent", "no_video_id", "Upload finished without a video ID.")
            return UploadStatus(complete=True, confirmed=total, video_id=video_id)
        if response.status_code == 308:
            rng = response.headers.get("Range")  # e.g. "bytes=0-524287"
            confirmed = int(rng.rsplit("-", 1)[1]) + 1 if rng and "-" in rng else 0
            return UploadStatus(complete=False, confirmed=confirmed)
        if response.status_code in (404, 410):
            raise ProviderError("session_gone", "session_expired", "The resumable upload session expired.",
                                http_status=response.status_code)
        raise classify(response)

    def upload_chunk(self, access_token: str, session: str, data: bytes, offset: int, total: int) -> UploadStatus:
        end = offset + len(data) - 1
        try:
            response = self._http.put(
                session,
                content=data,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {offset}-{end}/{total}",
                },
            )
        except httpx.TransportError as exc:
            raise UploadInterrupted("connection broke during chunk upload") from exc
        return self._progress(response, total)

    def query_upload(self, access_token: str, session: str, total: int) -> UploadStatus:
        try:
            response = self._http.put(
                session,
                content=b"",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Length": "0",
                    "Content-Range": f"bytes */{total}",
                },
            )
        except httpx.TransportError as exc:
            raise ProviderError("transient", "network", "Could not reach YouTube.") from exc
        return self._progress(response, total)

    @staticmethod
    def _video(item: dict) -> RemoteVideo:
        status = item.get("status", {})
        processing = item.get("processingDetails", {})
        return RemoteVideo(
            id=item["id"],
            privacy_status=status.get("privacyStatus", "private"),
            publish_at=_parse_time(status.get("publishAt")),
            upload_status=status.get("uploadStatus", "uploaded"),
            processing_status=processing.get("processingStatus"),
            failure_reason=status.get("failureReason") or status.get("rejectionReason")
            or processing.get("processingFailureReason"),
            title=item.get("snippet", {}).get("title", ""),
            raw_status=status,
            raw_snippet=item.get("snippet", {}),
        )

    def get_video(self, access_token: str, video_id: str) -> RemoteVideo | None:
        response = self._api(
            "GET", f"{API}/videos", access_token,
            params={"part": "snippet,status,processingDetails", "id": video_id},
        )
        items = response.json().get("items", [])
        return self._video(items[0]) if items else None

    def update_status(
        self, access_token: str, video: RemoteVideo, *, privacy: str, publish_at: datetime | None
    ) -> RemoteVideo:
        current = video.raw_status
        status = {
            "privacyStatus": privacy,
            # Merge mutable fields that videos.update would otherwise reset.
            "embeddable": current.get("embeddable", True),
            "publicStatsViewable": current.get("publicStatsViewable", True),
            "license": current.get("license", "youtube"),
        }
        if "selfDeclaredMadeForKids" in current:
            status["selfDeclaredMadeForKids"] = current["selfDeclaredMadeForKids"]
        if publish_at is not None:
            if privacy != "private":
                raise ValueError("publishAt requires privacyStatus=private")
            status["publishAt"] = _fmt_time(publish_at)
        response = self._api(
            "PUT", f"{API}/videos", access_token, params={"part": "status"},
            content=json.dumps({"id": video.id, "status": status}).encode(),
            headers={"Content-Type": "application/json; charset=UTF-8"},
        )
        return self._video({**response.json(), "processingDetails": {"processingStatus": video.processing_status}})

    def update_snippet(self, access_token: str, video: RemoteVideo, meta: UploadMetadata) -> RemoteVideo:
        snippet = {
            **{k: v for k, v in video.raw_snippet.items() if k in {"defaultAudioLanguage"}},
            "title": meta.title,
            "description": meta.description,
            "tags": meta.tags,
            "categoryId": meta.category_id,
        }
        if meta.default_language:
            snippet["defaultLanguage"] = meta.default_language
        response = self._api(
            "PUT", f"{API}/videos", access_token, params={"part": "snippet"},
            content=json.dumps({"id": video.id, "snippet": snippet}).encode(),
            headers={"Content-Type": "application/json; charset=UTF-8"},
        )
        body = response.json()
        return self._video({**body, "status": video.raw_status,
                            "processingDetails": {"processingStatus": video.processing_status}})

    def set_thumbnail(self, access_token: str, video_id: str, data: bytes, mime: str) -> None:
        self._api(
            "POST", f"{UPLOAD_API}/thumbnails/set", access_token,
            params={"videoId": video_id, "uploadType": "media"},
            content=data, headers={"Content-Type": mime},
        )

    def public_url(self, video_id: str) -> str | None:
        return f"https://www.youtube.com/watch?v={video_id}"
