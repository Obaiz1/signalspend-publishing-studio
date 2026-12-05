"""Serverless hosting (hosted demo): media kept in PostgreSQL, inline video verification, the bounded
worker tick behind a secret, platform client-IP header and the matching config rules."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from publishing_studio.config import ConfigError
from publishing_studio.context import build_context
from publishing_studio.main import create_app
from publishing_studio.media.storage import DatabaseStorage, StorageError
from publishing_studio.models import (
    BlobObject,
    BlobPart,
    MediaAsset,
    PublishJob,
    RateLimitHit,
    Schedule,
    SimRemoteVideo,
    WorkerHeartbeat,
)
from publishing_studio.worker.engine import Worker
from publishing_studio.worker.tick import TICK_WORKER_ID, run_tick

from .conftest import ADMIN_URL, BACKEND, make_settings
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
            "SELECT attstorage FROM pg_attribute WHERE attrelid = 'blob_parts'::regclass AND attname = 'data'"
        )).scalar()
    assert storage == "e"


# --------------------------------------------------------------------------- uploads in parts (> 4 MB)
def test_storage_parts_layout_ranges_copy(hosted):
    store = hosted.storage
    store.part_bytes = 1000  # small parts keep the test fast; production uses 4,000,000
    key, dst = _key("v.mp4", True), _key("v.mp4")
    data = bytes((i * 7) % 251 for i in range(3500))
    store.put_bytes(key, data, "video/mp4")
    with hosted.factory() as db:
        parts = db.execute(select(BlobPart.offset_bytes, BlobPart.size_bytes).where(BlobPart.key == key)
                           .order_by(BlobPart.offset_bytes)).all()
    assert [tuple(r) for r in parts] == [(0, 1000), (1000, 1000), (2000, 1000), (3000, 500)]
    for start, end in [(0, 0), (995, 1004), (999, 3001), (2999, 3499), (0, 3499), (3400, 9999)]:
        assert store.read_range(key, start, end) == data[start:end + 1], (start, end)
    store.copy(key, dst)
    assert store.read_all(dst, len(data)) == data
    store.delete(key)
    assert store.head(key) is None and store.read_all(dst, len(data)) == data
    # A multi-request upload: head reports what has arrived; a retried part replaces itself.
    up = _key("w.mp4", True)
    store.put_part(up, 1000, data[1000:2000], "video/mp4")
    assert store.head(up).size == 1000
    store.put_part(up, 0, data[:1000], "video/mp4")
    store.put_part(up, 0, data[:1000], "video/mp4")
    assert store.head(up).size == 2000 and store.read_all(up, 2000) == data[:2000]
    with pytest.raises(ValueError):
        store.put_part(up, 500, data[:10], "video/mp4")  # misaligned
    with pytest.raises(ValueError):
        store.put_part(up, 0, data[:1001], "video/mp4")  # longer than a part


def _put_parts(api: Api, upload: dict, data: bytes, order=None):
    size, part = len(data), upload["part_size"]
    offsets = list(range(0, size, part))
    for off in (order or offsets):
        end = min(size, off + part) - 1
        r = api.c.put(upload["url"], content=data[off:end + 1],
                      headers={**upload["headers"], "Content-Range": f"bytes {off}-{end}/{size}"})
        assert r.status_code == 200, r.text
    return offsets


def test_large_video_uploads_in_parts_previews_in_ranges_and_publishes(hapi, hosted, clock):
    hosted.storage.part_bytes = 64 * 1024
    p = hapi.project()
    small = hapi.init_upload(p["id"], "image", png_bytes(), "image/png", "front").json()
    assert "part_size" not in small["upload"]  # fits in one request
    data = mp4_bytes(300_000)
    init = hapi.init_upload(p["id"], "video", data, "video/mp4").json()
    assert init["upload"]["part_size"] == 64 * 1024
    offsets = _put_parts(hapi, init["upload"], data, order=None)
    _put_parts(hapi, init["upload"], data, order=[offsets[1]])  # a retried part is harmless
    assert len(offsets) == 5
    r = hapi.post(f"/media/uploads/{init['asset']['id']}/complete")
    assert r.status_code == 200 and r.json()["state"] == "ready", r.text
    url = hapi.get(f"/media/{init['asset']['id']}/preview").json()["url"]
    first = hapi.c.get(url, headers={"Range": "bytes=0-"})  # what a video player sends first
    assert first.status_code == 206 and first.headers["content-range"] == f"bytes 0-65535/{len(data)}"
    assert first.content == data[:65536]
    across = hapi.c.get(url, headers={"Range": "bytes=65530-65545"})
    assert across.status_code == 206 and across.content == data[65530:65546]
    whole = hapi.c.get(url)
    assert whole.status_code == 416 and whole.json()["code"] == "range_required"
    assert hapi.c.head(url).headers["content-length"] == str(len(data))
    # The worker reads the stored parts when it uploads to (simulated) YouTube.
    ch = hapi.connect_demo_channel()
    sid = hapi.create_schedule(hapi.schedule_body(p["id"], init["asset"]["id"], ch["id"])).json()["id"]
    clock.set(T10)
    waits: list[float] = []

    def fake_sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.advance(seconds=seconds)

    run_tick(hosted, budget_seconds=120, sleep=fake_sleep, monotonic=lambda: sum(waits))
    with hosted.factory() as db:
        assert db.get(Schedule, sid).state == "completed"
        assert [v.size_bytes for v in db.scalars(select(SimRemoteVideo))] == [len(data)]


def test_bad_parts_are_refused(hapi, hosted):
    hosted.storage.part_bytes = 64 * 1024
    p = hapi.project()
    data = mp4_bytes(200_000)
    init = hapi.init_upload(p["id"], "video", data, "video/mp4").json()
    url, headers = init["upload"]["url"], init["upload"]["headers"]
    n = len(data)

    def put(body: bytes, content_range: str):
        return hapi.c.put(url, content=body, headers={**headers, "Content-Range": content_range})

    assert put(data[100:65636], f"bytes 100-65635/{n}").status_code == 400  # not aligned to a part
    assert put(data[:65536], f"bytes 0-65535/{n + 1}").status_code == 400  # wrong total
    assert put(data[:1000], f"bytes 0-999/{n}").status_code == 400  # not a whole part
    assert put(data[:1000], f"bytes 0-65535/{n}").status_code == 400  # body shorter than its range
    assert put(data[:65536] + b"x", f"bytes 0-65535/{n}").status_code == 413
    assert put(data[:65536], "bytes */0").status_code == 400
    # A missing part is caught when the upload is completed.
    assert put(data[:65536], f"bytes 0-65535/{n}").status_code == 200
    r = hapi.post(f"/media/uploads/{init['asset']['id']}/complete")
    assert r.status_code == 422 and r.json()["code"] == "size_mismatch"


# --------------------------------------------------------------------------- shared rate limits
def test_rate_limits_are_shared_by_all_api_instances(tmp_path, database_url, clock, engine):
    settings = make_settings(tmp_path, database_url, register_per_hour=2, client_ip_header="x-real-ip")
    apps = [create_app(build_context(settings, clock=clock, engine=engine)) for _ in range(2)]

    def register(app, i: int):
        api = Api(TestClient(app, base_url="http://localhost:3004"))
        api.refresh_csrf()
        return api.post("/auth/register", {"email": f"shared{i}@example.com", "password": "correct horse battery",
                                           "display_name": "X", "timezone": "UTC"},
                        headers={"x-real-ip": "203.0.113.50"})

    codes = [register(apps[i % 2], i).status_code for i in range(3)]
    assert codes == [201, 201, 429]  # the second instance saw the first one's attempts
    refused = register(apps[1], 9)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 3000
    with engine.connect() as conn:
        hashes = conn.execute(select(RateLimitHit.key_hash)).scalars().all()
    assert hashes and all(len(h) == 64 and "@" not in h and "203.0" not in h for h in hashes)
    clock.advance(seconds=3601)
    assert register(apps[0], 10).status_code == 201  # the window slid past the old attempts
    clock.advance(days=2)
    Worker(build_context(settings, clock=clock, engine=engine), "prune").maintenance()
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(RateLimitHit)).scalar() == 0


# ------------------------------------------------------------------------- migration 0003 moves data
def test_migration_0003_splits_existing_blobs_and_downgrade_restores_them():
    import psycopg
    from alembic import command
    from alembic.config import Config

    name = os.environ.get("P4_TEST_DB", "publishing_test") + "_mig"
    base = ADMIN_URL.rpartition("/")[0]
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{name}"')
    try:
        url = f"{base}/{name}"
        cfg = Config(str(BACKEND / "alembic.ini"))
        cfg.attributes["url"] = url.replace("postgresql://", "postgresql+psycopg://")
        command.upgrade(cfg, "0002")
        big = bytes((i * 13) % 256 for i in range(9_000_123))  # three parts of 4,000,000 bytes or less
        key, empty = _key("old.mp4"), _key("empty.bin")
        with psycopg.connect(url) as conn:
            conn.execute("INSERT INTO blob_objects (key, content_type, size_bytes, data) VALUES (%s, %s, %s, %s)",
                         (key, "video/mp4", len(big), big))
            conn.execute("INSERT INTO blob_objects (key, content_type, size_bytes, data) VALUES (%s, '', 0, '')",
                         (empty,))
        command.upgrade(cfg, "0003")
        with psycopg.connect(url) as conn:
            rows = conn.execute("SELECT offset_bytes, size_bytes, data FROM blob_parts WHERE key = %s "
                                "ORDER BY offset_bytes", (key,)).fetchall()
            assert [(r[0], r[1]) for r in rows] == [(0, 4_000_000), (4_000_000, 4_000_000), (8_000_000, 1_000_123)]
            assert b"".join(bytes(r[2]) for r in rows) == big
            assert conn.execute("SELECT count(*) FROM blob_objects").fetchone()[0] == 2
        command.downgrade(cfg, "0002")
        with psycopg.connect(url) as conn:
            size, data = conn.execute("SELECT size_bytes, data FROM blob_objects WHERE key = %s", (key,)).fetchone()
            assert size == len(big) and bytes(data) == big
            assert conn.execute("SELECT size_bytes FROM blob_objects WHERE key = %s", (empty,)).fetchone()[0] == 0
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
