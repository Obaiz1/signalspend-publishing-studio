"""Serverless hosting (hosted demo): media kept in PostgreSQL, inline video verification, the bounded
worker tick behind a secret, platform client-IP header and the matching config rules."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from publishing_studio.config import ConfigError
from publishing_studio.context import build_context
from publishing_studio.main import create_app
from publishing_studio.media.storage import DatabaseStorage, StorageError
from publishing_studio.models import BlobObject, MediaAsset, PublishJob, Schedule, SimRemoteVideo, WorkerHeartbeat
from publishing_studio.worker.tick import TICK_WORKER_ID, run_tick

from .conftest import make_settings
from .helpers import Api, P, mp4_bytes, png_bytes

SECRET = "t" * 40
T10 = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)  # 15:00 Asia/Karachi


@pytest.fixture
def hosted(tmp_path, database_url, clock, engine):
    settings = make_settings(tmp_path, database_url, storage_backend="database", inline_video_verify=True,
                             worker_tick_secret=SECRET, worker_period_minutes=5, client_ip_header="x-real-ip",
                             sim_processing_seconds=10)
    return build_context(settings, clock=clock, engine=engine)


@pytest.fixture
def hapi(hosted) -> Api:
    api = Api(TestClient(create_app(hosted), base_url="http://localhost:3004"))
    api.register("host@example.com")
    return api


def blob_count(ctx) -> int:
    with ctx.factory() as db:
        return db.scalar(select(func.count()).select_from(BlobObject))


# ----------------------------------------------------------------------------------------- storage
def _key(name: str, staging: bool = False) -> str:
    u = str(uuid.uuid4())
    return ("staging/" if staging else "") + f"users/{u}/projects/{u}/{u}/{name}"


def test_database_storage_round_trip_range_copy_delete(hosted):
    store = hosted.storage
    ab, cd, ef, eg = _key("b.bin", True), _key("d.bin"), _key("f.bin"), _key("g.bin")
    assert isinstance(store, DatabaseStorage) and store.kind == "database"
    data = bytes(range(256)) * 40
    store.put_bytes(ab, data, "application/octet-stream")
    info = store.head(ab)
    assert info is not None and info.size == len(data) and info.content_type == "application/octet-stream"
    assert store.read_all(ab, len(data)) == data
    with pytest.raises(OverflowError):
        store.read_all(ab, len(data) - 1)
    assert store.read_range(ab, 10, 14) == data[10:15]
    assert store.read_range(ab, len(data) - 3, len(data) + 100) == data[-3:]
    store.copy(ab, cd)
    assert store.read_all(cd, len(data)) == data
    with pytest.raises(StorageError):
        store.copy(_key("missing"), _key("x"))
    assert store.write_stream(ef, iter([b"ab", b"cd"]), 10) == 4
    with pytest.raises(OverflowError):
        store.write_stream(eg, iter([b"abc", b"def"]), 5)
    store.delete(ab)
    store.delete(ab)  # idempotent
    assert store.head(ab) is None
    with pytest.raises(StorageError):
        store.read_all(ab, 10)
    with pytest.raises(ValueError):
        store.put_bytes("../x", b"", "")


def test_database_backend_is_demo_only(tmp_path, database_url):
    with pytest.raises(ConfigError, match="demo mode only"):
        make_settings(tmp_path, database_url, mode="live", storage_backend="database")


def test_tick_secret_must_be_long(tmp_path, database_url):
    with pytest.raises(ConfigError, match="WORKER_TICK_SECRET"):
        make_settings(tmp_path, database_url, worker_tick_secret="short")


# ------------------------------------------------------------------------------------- media flows
def test_image_upload_preview_and_meta_with_database_storage(hapi, hosted):
    meta = hapi.get("/meta").json()
    assert meta["storage"] == "database-demo"
    assert meta["worker"] == {"schedule": "periodic", "period_minutes": 5}
    assert hapi.get("/media/usage").json()["storage"] == "Hosted demo database (not Cloudflare R2)"
    assert hapi.get("/health/ready").json()["checks"]["storage"] == "database"
    p = hapi.project()
    data = png_bytes(color=(1, 2, 3))
    r = hapi.upload(p["id"], "image", data, "image/png", "front")
    assert r.status_code == 200 and r.json()["state"] == "ready", r.text
    with hosted.factory() as db:
        asset = db.get(MediaAsset, r.json()["id"])
        assert asset.staging_key is None
        keys = list(db.scalars(select(BlobObject.key)))
    assert keys == [asset.storage_key]  # staging copy removed, only the final object is stored
    assert not (hosted.settings.storage_dir).exists()  # nothing written to local disk
    url = hapi.get(f"/media/{asset.id}/preview").json()["url"]
    got = hapi.c.get(url)
    assert got.status_code == 200 and got.content == data
    assert got.headers["content-type"] == "image/png" and got.headers["cache-control"] == "private, no-store"
    assert got.headers["x-content-type-options"] == "nosniff"


def test_video_verified_inline_and_range_preview(hapi, hosted):
    p = hapi.project()
    data = mp4_bytes(300_000)
    r = hapi.upload(p["id"], "video", data, "video/mp4")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "ready" and r.json()["duration_ms"] == 5000  # no worker needed
    with hosted.factory() as db:
        assert db.scalar(select(func.count()).select_from(PublishJob)) == 0
    url = hapi.get(f"/media/{r.json()['id']}/preview").json()["url"]
    part = hapi.c.get(url, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == data[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(data)}"
    tail = hapi.c.get(url, headers={"Range": "bytes=-10"})
    assert tail.status_code == 206 and tail.content == data[-10:]
    open_end = hapi.c.get(url, headers={"Range": f"bytes={len(data) - 4}-"})
    assert open_end.status_code == 206 and open_end.content == data[-4:]
    bad = hapi.c.get(url, headers={"Range": f"bytes={len(data)}-"})
    assert bad.status_code == 416 and bad.headers["content-range"] == f"bytes */{len(data)}"
    head = hapi.c.head(url)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(data))
    full = hapi.c.get(url)
    assert full.status_code == 200 and full.content == data and full.headers["accept-ranges"] == "bytes"


def test_bad_video_rejected_inline(hapi, hosted):
    p = hapi.project()
    r = hapi.upload(p["id"], "video", mp4_bytes(200_000, with_moov=False), "video/mp4")
    assert r.status_code == 422, r.text
    assert blob_count(hosted) == 0  # rejected bytes are not kept


def test_blob_put_over_signed_size_is_refused(hapi, hosted):
    p = hapi.project()
    data = png_bytes()
    init = hapi.init_upload(p["id"], "image", data, "image/png", "front").json()
    assert hapi.put_blob(init["upload"], data + b"x" * 10).status_code == 413
    assert blob_count(hosted) == 0


# ------------------------------------------------------------------------------------- worker tick
def test_tick_endpoint_requires_secret(hapi, tmp_path, database_url, clock, engine):
    url = f"{P}/internal/worker-tick"
    assert hapi.c.post(url).status_code == 401
    assert hapi.c.post(url, headers={"Authorization": "Bearer " + "x" * 40}).status_code == 401
    assert hapi.c.get(url, headers={"Authorization": SECRET}).status_code == 401
    ok = hapi.c.get(url, headers={"Authorization": f"Bearer {SECRET}"})
    assert ok.status_code == 200 and ok.json()["status"] == "ok" and ok.json()["steps"] == 0
    assert "/internal/worker-tick" not in hapi.c.get("/openapi.json").text
    # Without a configured secret the route does not exist.
    plain = build_context(make_settings(tmp_path, database_url), clock=clock, engine=engine)
    c = TestClient(create_app(plain), base_url="http://localhost:3004")
    assert c.post(url, headers={"Authorization": f"Bearer {SECRET}"}).status_code == 404


def test_one_tick_carries_a_due_upload_to_completion(hapi, hosted, clock):
    p = hapi.project()
    video = hapi.upload(p["id"], "video", mp4_bytes(300_000), "video/mp4").json()
    ch = hapi.connect_demo_channel()
    r = hapi.create_schedule(hapi.schedule_body(p["id"], video["id"], ch["id"]))
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    # Not due: the tick heartbeats and returns at once.
    out = run_tick(hosted, budget_seconds=60, sleep=lambda s: pytest.fail("should not wait"))
    assert out["steps"] == 0 and out["next_job_in_seconds"] == pytest.approx(3600, abs=1)
    with hosted.factory() as db:
        assert db.get(WorkerHeartbeat, TICK_WORKER_ID) is not None

    # Due: one tick uploads, waits out simulated processing (fake time) and finishes.
    clock.set(T10)
    waits: list[float] = []

    def fake_sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.advance(seconds=seconds)

    elapsed = {"t": 0.0}

    def fake_monotonic() -> float:
        return elapsed["t"] + sum(waits)

    out = run_tick(hosted, budget_seconds=120, sleep=fake_sleep, monotonic=fake_monotonic)
    with hosted.factory() as db:
        s = db.get(Schedule, sid)
        assert s.state == "completed", (s.state, out)
        assert s.provider_video_id.startswith("SIM-")
        vids = list(db.scalars(select(SimRemoteVideo)))
    assert len(vids) == 1 and vids[0].size_bytes == 300_000
    assert out["steps"] >= 2 and waits and max(waits) <= 10
    assert hapi.get("/dashboard").json()["worker"]["status"] == "online"


def test_tick_respects_budget(hapi, hosted, clock):
    p = hapi.project()
    video = hapi.upload(p["id"], "video", mp4_bytes(300_000), "video/mp4").json()
    ch = hapi.connect_demo_channel()
    sid = hapi.create_schedule(hapi.schedule_body(p["id"], video["id"], ch["id"])).json()["id"]
    clock.set(T10)
    # Budget too short to wait for processing: the tick stops and a later tick finishes the job.
    out = run_tick(hosted, budget_seconds=5, sleep=lambda s: pytest.fail("should not wait"))
    with hosted.factory() as db:
        assert db.get(Schedule, sid).state != "completed"
    assert out["next_job_in_seconds"] is not None and out["next_job_in_seconds"] > 0
    clock.advance(seconds=out["next_job_in_seconds"] + 1)
    for _ in range(5):
        run_tick(hosted, budget_seconds=5, sleep=lambda s: None)
        with hosted.factory() as db:
            if db.get(Schedule, sid).state == "completed":
                break
        clock.advance(seconds=15)
    with hosted.factory() as db:
        assert db.get(Schedule, sid).state == "completed"


# --------------------------------------------------------------------------------------- client IP
def test_client_ip_header_drives_rate_limit(hosted):
    c = TestClient(create_app(hosted), base_url="http://localhost:3004")
    api = Api(c)
    limit = hosted.settings.register_per_hour
    for i in range(limit):
        api.refresh_csrf()
        r = api.post("/auth/register", {"email": f"ip{i}@example.com", "password": "correct horse battery",
                                        "display_name": "X", "timezone": "UTC"},
                     headers={"x-real-ip": "203.0.113.7"})
        assert r.status_code == 201, r.text
        c.cookies.clear()
        api.csrf = ""
    api.refresh_csrf()
    body = {"email": "ipx@example.com", "password": "correct horse battery", "display_name": "X", "timezone": "UTC"}
    assert api.post("/auth/register", body, headers={"x-real-ip": "203.0.113.7"}).status_code == 429
    assert api.post("/auth/register", body, headers={"x-real-ip": "198.51.100.9"}).status_code == 201


def test_migration_stores_blob_data_out_of_line(engine):
    with engine.connect() as conn:
        storage = conn.execute(text(
            "SELECT attstorage FROM pg_attribute WHERE attrelid = 'blob_objects'::regclass AND attname = 'data'"
        )).scalar()
    assert storage == "e"
