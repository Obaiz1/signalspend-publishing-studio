"""Contract tests for the real Google adapter against a fake Google server (httpx.MockTransport).
No network: these verify request shapes and the resumable-upload protocol handling."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from publishing_studio.security import RedactingFilter, redact
from publishing_studio.youtube.google import GoogleYouTube, classify
from publishing_studio.youtube.provider import ProviderError, RemoteVideo, UploadInterrupted, UploadMetadata

SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=SECRET123"


class FakeGoogle:
    def __init__(self):
        self.received = 0
        self.total = 0
        self.requests: list[httpx.Request] = []
        self.insert_body: dict | None = None
        self.drop_next_chunk = False
        self.video_status = {"privacyStatus": "private", "uploadStatus": "processed", "embeddable": False,
                             "publicStatsViewable": False, "license": "youtube"}
        self.update_body: dict | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.startswith("https://oauth2.googleapis.com/token"):
            form = parse_qs(request.content.decode())
            if form.get("grant_type") == ["refresh_token"] and form["refresh_token"] == ["bad"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "ya29.new", "expires_in": 3599,
                                             "scope": "https://www.googleapis.com/auth/youtube.force-ssl",
                                             "refresh_token": "1//refresh-token-value-123456789"})
        if request.method == "POST" and "/upload/youtube/v3/videos" in url:
            self.insert_body = json.loads(request.content)
            self.total = int(request.headers["X-Upload-Content-Length"])
            return httpx.Response(200, headers={"Location": SESSION})
        if request.method == "PUT" and url == SESSION:
            rng = request.headers["Content-Range"]
            if rng.startswith("bytes */"):
                if self.received >= self.total:
                    return httpx.Response(201, json={"id": "abcDEF12345"})
                hdr = {"Range": f"bytes=0-{self.received - 1}"} if self.received else {}
                return httpx.Response(308, headers=hdr)
            start = int(rng.split(" ")[1].split("-")[0])
            assert start == self.received, "client must resume from the confirmed offset"
            self.received += len(request.content)
            if self.drop_next_chunk:
                self.drop_next_chunk = False
                raise httpx.ReadTimeout("response lost", request=request)
            if self.received >= self.total:
                return httpx.Response(201, json={"id": "abcDEF12345"})
            return httpx.Response(308, headers={"Range": f"bytes=0-{self.received - 1}"})
        if request.method == "GET" and "/youtube/v3/videos" in url:
            return httpx.Response(200, json={"items": [{"id": "abcDEF12345", "status": self.video_status,
                                                        "snippet": {"title": "T"},
                                                        "processingDetails": {"processingStatus": "succeeded"}}]})
        if request.method == "PUT" and "/youtube/v3/videos" in url:
            self.update_body = json.loads(request.content)
            return httpx.Response(200, json={"id": "abcDEF12345", **self.update_body})
        if "/youtube/v3/channels" in url:
            return httpx.Response(200, json={"items": [{"id": "UCxyz", "snippet": {"title": "Real channel"}}]})
        return httpx.Response(404, json={"error": {"code": 404, "errors": [{"reason": "notFound"}]}})


@pytest.fixture
def fake():
    return FakeGoogle()


@pytest.fixture
def g(fake):
    return GoogleYouTube(client_id="cid", client_secret="secret", redirect_uri="https://app.example/cb",
                         transport=httpx.MockTransport(fake))


META = UploadMetadata(title="T", description="D", tags=["a"], category_id="22", default_language=None,
                      made_for_kids=False, contains_synthetic_media=True)


def test_authorization_url_uses_pkce_offline_and_exact_scope(g):
    url = g.authorization_url(state="st", code_challenge="cc")
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert q["scope"] == ["https://www.googleapis.com/auth/youtube.force-ssl"]
    assert q["redirect_uri"] == ["https://app.example/cb"] and q["state"] == ["st"]


def test_insert_is_always_private_and_discloses_synthetic_media(g, fake):
    session = g.start_upload("ya29.tok", META, 1000, "video/mp4")
    assert session == SESSION
    assert fake.insert_body["status"]["privacyStatus"] == "private"
    assert fake.insert_body["status"]["selfDeclaredMadeForKids"] is False
    assert fake.insert_body["status"]["containsSyntheticMedia"] is True
    req = fake.requests[-1]
    assert parse_qs(urlparse(str(req.url)).query)["uploadType"] == ["resumable"]


def test_resumable_chunks_308_and_completion(g, fake):
    data = bytes(range(256)) * 4000  # 1,024,000 bytes
    session = g.start_upload("tok", META, len(data), "video/mp4")
    offset, chunk = 0, 256 * 1024
    while True:
        st = g.upload_chunk("tok", session, data[offset:offset + chunk], offset, len(data))
        if st.complete:
            break
        assert st.confirmed == offset + chunk
        offset = st.confirmed
    assert st.video_id == "abcDEF12345"


def test_lost_response_is_recovered_by_status_query(g, fake):
    data = b"x" * (512 * 1024)
    session = g.start_upload("tok", META, len(data), "video/mp4")
    fake.drop_next_chunk = True
    with pytest.raises(UploadInterrupted):
        g.upload_chunk("tok", session, data[: 256 * 1024], 0, len(data))
    st = g.query_upload("tok", session, len(data))
    assert not st.complete and st.confirmed == 256 * 1024
    fake.drop_next_chunk = True
    with pytest.raises(UploadInterrupted):
        g.upload_chunk("tok", session, data[256 * 1024:], 256 * 1024, len(data))
    st = g.query_upload("tok", session, len(data))
    assert st.complete and st.video_id == "abcDEF12345"  # no second insert needed


def test_status_merge_and_publish_at_rules(g, fake):
    remote = g.get_video("tok", "abcDEF12345")
    when = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    g.update_status("tok", remote, privacy="private", publish_at=when)
    st = fake.update_body["status"]
    assert st["privacyStatus"] == "private" and st["publishAt"] == "2030-01-01T12:00:00.000Z"
    # Mutable fields that videos.update would reset are sent back with their current values.
    assert st["embeddable"] is False and st["publicStatsViewable"] is False and st["license"] == "youtube"
    with pytest.raises(ValueError):
        g.update_status("tok", remote, privacy="public", publish_at=when)


def test_token_exchange_refresh_and_invalid_grant(g):
    t = g.exchange_code("code", "verifier")
    assert t.refresh_token and "youtube.force-ssl" in t.scopes[0]
    assert t.expires_at > datetime.now(UTC) + timedelta(minutes=50)
    with pytest.raises(ProviderError) as exc:
        g.refresh("bad")
    assert exc.value.kind == "auth" and exc.value.code == "invalid_grant"


@pytest.mark.parametrize("status,body,kind,code", [
    (403, {"error": {"errors": [{"reason": "quotaExceeded"}]}}, "quota", "quotaExceeded"),
    (403, {"error": {"errors": [{"reason": "uploadLimitExceeded"}]}}, "quota", "uploadLimitExceeded"),
    (403, {"error": {"errors": [{"reason": "insufficientPermissions"}]}}, "auth", "insufficientPermissions"),
    (403, {"error": {"errors": [{"reason": "forbidden"}]}}, "auth", "forbidden"),
    (403, {"error": {"errors": [{"reason": "videoNotEligible"}]}}, "forbidden", "videoNotEligible"),
    (429, {}, "transient", "rate_limited"),
    (503, {}, "transient", "http_503"),
    (400, {"error": {"errors": [{"reason": "invalidTitle"}]}}, "permanent", "invalidTitle"),
    (404, {"error": {"errors": [{"reason": "videoNotFound"}]}}, "not_found", "videoNotFound"),
])
def test_error_classification(status, body, kind, code):
    err = classify(httpx.Response(status, json=body, headers={"Retry-After": "7"}))
    assert (err.kind, err.code) == (kind, code)
    assert "quotaExceeded" not in err.message  # raw provider bodies are not echoed
    if status in (429, 503):
        assert err.retry_after == 7


def test_session_gone_maps_to_session_gone():
    with pytest.raises(ProviderError) as exc:
        GoogleYouTube._progress(httpx.Response(404), 10)
    assert exc.value.kind == "session_gone"


def test_redaction_of_tokens_and_signed_urls(caplog):
    text = (f"PUT {SESSION} Authorization: Bearer ya29.abc.def refresh_token=1//0gabcdefghijklmnopqrstuvwxyz "
            "https://acct.r2.cloudflarestorage.com/b/k?X-Amz-Signature=deadbeef&X-Amz-Credential=AKIA")
    out = redact(text)
    for secret in ("SECRET123", "ya29.abc", "1//0gabc", "deadbeef", "AKIA"):
        assert secret not in out
    logger = logging.getLogger("redaction-test")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="redaction-test"):
        logger.info("token=%s", "ya29.secretvalue")
    assert "ya29.secretvalue" not in caplog.text


def test_remote_video_helpers():
    v = RemoteVideo(id="x", privacy_status="private", publish_at=None, upload_status="processed",
                    processing_status="succeeded")
    assert v.processed and not v.failed
    v2 = RemoteVideo(id="x", privacy_status="private", publish_at=None, upload_status="rejected",
                     processing_status=None)
    assert v2.failed
