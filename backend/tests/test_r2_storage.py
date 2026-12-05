"""Offline tests of the Cloudflare R2 adapter.

botocore's Stubber answers every call in-process, so nothing reaches Cloudflare. These tests check what the
adapter asks R2 for and how it maps answers; they do not prove that a real bucket accepts the requests (that is
``scripts/r2_smoke.py``, which needs the owner's credentials).
"""

import io
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from publishing_studio.media.storage import R2Storage, StorageError

ENDPOINT = "https://example-account.r2.cloudflarestorage.com"
BUCKET = "p4-test-bucket"


def _key(name: str = "original.mp4", staging: bool = False) -> str:
    u, p, a = (uuid.uuid4() for _ in range(3))
    return f"{'staging/' if staging else ''}users/{u}/projects/{p}/{a}/{name}"


@pytest.fixture
def r2():
    storage = R2Storage(endpoint_url=ENDPOINT, access_key="AKIDEXAMPLE", secret_key="not-a-real-secret",
                        bucket=BUCKET)
    with Stubber(storage._client) as stub:
        yield storage, stub
        stub.assert_no_pending_responses()


def _body(data: bytes) -> StreamingBody:
    return StreamingBody(io.BytesIO(data), len(data))


def test_presigned_put_is_path_style_signed_and_short_lived(r2):
    storage, _ = r2
    key = _key(staging=True)
    signed = storage.presign_put(key, "video/mp4", 1234, 600)
    parts = urlsplit(signed.url)
    query = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}" == ENDPOINT
    assert parts.path == f"/{BUCKET}/{key}"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == ["600"]
    assert "content-type" in query["X-Amz-SignedHeaders"][0]  # the browser must send the declared type
    assert signed.method == "PUT" and signed.headers == {"Content-Type": "video/mp4"}


def test_presigned_get_forces_private_no_store_and_type(r2):
    storage, _ = r2
    signed = storage.presign_get(_key(), 300, "video/mp4")
    query = parse_qs(urlsplit(signed.url).query)
    assert query["response-cache-control"] == ["private, no-store"]
    assert query["response-content-type"] == ["video/mp4"]
    assert query["X-Amz-Expires"] == ["300"]


def test_unsafe_keys_are_refused_before_signing(r2):
    storage, _ = r2
    for bad in ["../etc/passwd", "users/x/projects/y/z/a.mp4", _key("a/../b.mp4"), "other-bucket/key"]:
        with pytest.raises(ValueError):
            storage.presign_put(bad, "video/mp4", 1, 60)


def test_head_maps_found_and_missing(r2):
    storage, stub = r2
    key = _key()
    stub.add_response("head_object", {"ContentLength": 42, "ContentType": "video/mp4", "ETag": '"abc"'},
                      {"Bucket": BUCKET, "Key": key})
    stub.add_client_error("head_object", service_error_code="404", http_status_code=404,
                          expected_params={"Bucket": BUCKET, "Key": key})
    info = storage.head(key)
    assert (info.size, info.content_type, info.etag) == (42, "video/mp4", "abc")
    assert storage.head(key) is None


def test_access_denied_becomes_a_safe_storage_error(r2):
    storage, stub = r2
    stub.add_client_error("head_object", service_error_code="AccessDenied", http_status_code=403,
                          service_message="secret-ish provider detail")
    with pytest.raises(StorageError) as exc:
        storage.head(_key())
    assert "AccessDenied" in str(exc.value) and "secret-ish" not in str(exc.value)


def test_ranged_read_and_size_limited_download(r2):
    storage, stub = r2
    key = _key()
    stub.add_response("get_object", {"Body": _body(b"0123")}, {"Bucket": BUCKET, "Key": key, "Range": "bytes=0-3"})
    assert storage.read_range(key, 0, 3) == b"0123"

    stub.add_response("get_object", {"Body": _body(b"x" * 10)}, {"Bucket": BUCKET, "Key": key})
    out = io.BytesIO()
    assert storage.download_to(key, out, max_bytes=10) == 10

    stub.add_response("get_object", {"Body": _body(b"x" * 11)}, {"Bucket": BUCKET, "Key": key})
    with pytest.raises(OverflowError):
        storage.download_to(key, io.BytesIO(), max_bytes=10)


def test_copy_from_staging_and_idempotent_delete(r2):
    storage, stub = r2
    src, dst = _key(staging=True), _key()
    stub.add_response("copy_object", {}, {"Bucket": BUCKET, "Key": dst, "MetadataDirective": "COPY",
                                          "CopySource": {"Bucket": BUCKET, "Key": src}})
    stub.add_response("delete_object", {}, {"Bucket": BUCKET, "Key": src})
    stub.add_client_error("delete_object", service_error_code="NoSuchKey", http_status_code=404,
                          expected_params={"Bucket": BUCKET, "Key": src})
    storage.copy(src, dst)
    storage.delete(src)
    storage.delete(src)  # already gone: not an error
