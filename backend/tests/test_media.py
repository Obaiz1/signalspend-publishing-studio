"""Uploads: signed PUT, verification, spoofing, limits, quota races, preview, deletion and cleanup."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from publishing_studio.media.storage import check_key
from publishing_studio.media.verify import VerificationError, verify_file
from publishing_studio.models import MediaAsset, PublishJob
from publishing_studio.worker.engine import Worker

from .helpers import Api, jpeg_bytes, mp4_bytes, png_bytes, ready_video


def test_multi_angle_images_preview_reorder_and_brief(user, ctx):
    p = user.project()
    ids = []
    for angle, color in (("front", (10, 20, 30)), ("back", (40, 50, 60)), ("left", (70, 80, 90))):
        r = user.upload(p["id"], "image", png_bytes(color=color), "image/png", angle)
        assert r.status_code == 200, r.text
        asset = r.json()
        assert asset["state"] == "ready" and asset["angle"] == angle and asset["width"] == 800
        assert asset["sha256"] and len(asset["sha256"]) == 64
        ids.append(asset["id"])
    detail = user.get(f"/projects/{p['id']}").json()
    assert [i["angle"] for i in detail["images"]] == ["front", "back", "left"]
    # Final objects live under the documented key layout; staging copies are gone.
    with ctx.factory() as db:
        a = db.get(MediaAsset, ids[0])
        assert a.storage_key == f"users/{a.user_id}/projects/{a.project_id}/{a.id}/original.png"
        assert a.staging_key is None
    assert not list((ctx.settings.storage_dir / "staging").rglob("*.png"))
    # Reorder + angle edit.
    r = user.post(f"/projects/{p['id']}/images/reorder", {"order": [ids[2], ids[0], ids[1]]})
    assert r.status_code == 200
    assert user.patch(f"/media/{ids[1]}", {"angle": "detail", "label": "Stitching"}).status_code == 200
    detail = user.get(f"/projects/{p['id']}").json()
    assert [i["id"] for i in detail["images"]] == [ids[2], ids[0], ids[1]]
    assert detail["images"][2]["angle"] == "detail"
    # Preview: short-lived signed URL that actually serves the bytes.
    prev = user.get(f"/media/{ids[0]}/preview")
    assert prev.status_code == 200 and prev.headers["cache-control"] == "no-store"
    got = user.c.get(prev.json()["url"])
    assert got.status_code == 200 and got.content == png_bytes(color=(10, 20, 30))
    brief = user.get(f"/projects/{p['id']}/brief").json()
    assert brief["image_count"] == 3 and "does not generate" not in brief["brief"]
    assert "MP4" in brief["brief"] and "front view" in brief["brief"]


def test_angle_required_and_mime_limits(user):
    p = user.project()
    r = user.init_upload(p["id"], "image", png_bytes(), "image/png", angle=None)
    assert r.status_code == 422 and "angle" in r.json()["field_errors"]
    r = user.init_upload(p["id"], "image", b"x" * 10, "image/gif", angle="front")
    assert r.status_code == 422 and "mime" in r.json()["field_errors"]
    r = user.post("/media/uploads/init", {"project_id": p["id"], "kind": "video", "filename": "big.mp4",
                                          "mime": "video/mp4", "size": 21 * 1024 * 1024})
    assert r.status_code == 422 and "size" in r.json()["field_errors"]
    r = user.init_upload(p["id"], "thumbnail", png_bytes(), "image/webp")
    assert r.status_code == 422


def test_mime_spoof_and_corrupt_files_are_rejected(user, ctx):
    p = user.project()
    # Declared PNG, actually JPEG.
    data = jpeg_bytes()
    init = user.init_upload(p["id"], "image", data, "image/png", "front").json()
    assert user.put_blob(init["upload"], data).status_code == 200
    r = user.post(f"/media/uploads/{init['asset']['id']}/complete")
    assert r.status_code == 422 and "declared as image/png" in r.json()["message"]
    # Truncated PNG.
    bad = png_bytes()[:200]
    init = user.init_upload(p["id"], "image", bad, "image/png", "back").json()
    user.put_blob(init["upload"], bad)
    r = user.post(f"/media/uploads/{init['asset']['id']}/complete")
    assert r.status_code == 422 and "corrupt" in r.json()["message"]
    # HTML pretending to be a video, verified by the worker.
    fake = b"<html><script>alert(1)</script></html>" + b" " * 1000
    init = user.init_upload(p["id"], "video", fake, "video/mp4").json()
    user.put_blob(init["upload"], fake)
    assert user.post(f"/media/uploads/{init['asset']['id']}/complete").json()["state"] == "verifying"
    Worker(ctx, "w").run_once(5)
    asset = user.get(f"/media/{init['asset']['id']}").json()["asset"]
    assert asset["state"] == "rejected" and "do not match" in asset["reject_reason"]
    # Rejected assets cannot be previewed.
    assert user.get(f"/media/{init['asset']['id']}/preview").status_code == 409


def test_video_verification_facts_and_quicktime_refused(user, ctx, tmp_path):
    p = user.project()
    asset = ready_video(user, p["id"], ctx)
    assert asset["duration_ms"] == 5000 and (asset["width"], asset["height"]) == (1280, 720)
    assert asset["video_codec"] == "avc1" and asset["audio_codec"] == "mp4a"
    mov = tmp_path / "x.mp4"
    mov.write_bytes(mp4_bytes(5000, brand=b"qt  "))
    with pytest.raises(VerificationError, match="container"):
        verify_file(mov, kind="video", declared_mime="video/mp4", max_bytes=10**7)
    nomoov = tmp_path / "y.mp4"
    nomoov.write_bytes(mp4_bytes(5000, with_moov=False))
    with pytest.raises(VerificationError, match="moov"):
        verify_file(nomoov, kind="video", declared_mime="video/mp4", max_bytes=10**7)


def test_thumbnail_minimum_size(user):
    p = user.project()
    r = user.upload(p["id"], "thumbnail", jpeg_bytes(320, 180), "image/jpeg")
    assert r.status_code == 422 and "640" in r.json()["message"]
    r = user.upload(p["id"], "thumbnail", jpeg_bytes(1280, 720), "image/jpeg")
    assert r.status_code == 200 and r.json()["state"] == "ready"


def test_size_mismatch_overflow_and_signed_put_rules(user, ctx):
    p = user.project()
    data = png_bytes()
    init = user.init_upload(p["id"], "image", data, "image/png", "front").json()
    # More bytes than signed are refused by the blob endpoint (413), nothing published.
    assert user.put_blob(init["upload"], data + b"extra").status_code == 413
    # Wrong content type for the signature.
    r = user.c.put(init["upload"]["url"], content=data, headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 403
    # Tampered signature.
    assert user.c.put(init["upload"]["url"][:-3] + "abc", content=data,
                      headers=init["upload"]["headers"]).status_code == 403
    # Fewer bytes than declared: rejected at completion.
    assert user.put_blob(init["upload"], data[:-10]).status_code == 200
    r = user.post(f"/media/uploads/{init['asset']['id']}/complete")
    assert r.status_code == 422 and r.json()["code"] == "size_mismatch"


def test_complete_is_idempotent_and_missing_upload_conflicts(user):
    p = user.project()
    data = png_bytes()
    init = user.init_upload(p["id"], "image", data, "image/png", "front").json()
    aid = init["asset"]["id"]
    assert user.post(f"/media/uploads/{aid}/complete").status_code == 409  # not uploaded yet
    user.put_blob(init["upload"], data)
    first = user.post(f"/media/uploads/{aid}/complete")
    second = user.post(f"/media/uploads/{aid}/complete")
    assert first.status_code == second.status_code == 200
    assert first.json()["sha256"] == second.json()["sha256"]


def test_expired_intent_and_signed_url_expiry(user, clock, ctx):
    p = user.project()
    data = png_bytes()
    init = user.init_upload(p["id"], "image", data, "image/png", "front").json()
    clock.advance(minutes=ctx.settings.upload_intent_minutes + 1)
    assert user.put_blob(init["upload"], data).status_code == 403  # signed PUT expired
    r = user.post(f"/media/uploads/{init['asset']['id']}/complete")
    assert r.status_code == 409 and r.json()["code"] == "upload_expired"
    ok = user.upload(p["id"], "image", data, "image/png", "front").json()
    url = user.get(f"/media/{ok['id']}/preview").json()["url"]
    assert user.c.get(url).status_code == 200
    clock.advance(seconds=ctx.settings.signed_url_seconds + 1)
    assert user.c.get(url).status_code == 403


def test_worker_expires_abandoned_intents(user, clock, ctx):
    p = user.project()
    init = user.init_upload(p["id"], "image", png_bytes(), "image/png", "front").json()
    user.put_blob(init["upload"], png_bytes())
    clock.advance(minutes=ctx.settings.upload_intent_minutes + 1)
    assert Worker(ctx, "m").maintenance()["expired_intents"] == 1
    Worker(ctx, "m").run_once(5)  # storage_cleanup deletes the staged object
    asset = user.get(f"/media/{init['asset']['id']}").json()["asset"]
    assert asset["state"] == "rejected"
    assert not list(Path(ctx.settings.storage_dir).rglob("*.png"))


def test_cross_user_media_access(user, other, ctx):
    p = user.project()
    asset = user.upload(p["id"], "image", png_bytes(), "image/png", "front").json()
    assert other.get(f"/media/{asset['id']}").status_code == 404
    assert other.get(f"/media/{asset['id']}/preview").status_code == 404
    assert other.delete(f"/media/{asset['id']}").status_code == 404
    assert other.post(f"/media/uploads/{asset['id']}/complete").status_code == 404
    assert other.get("/media").json()["items"] == []


def test_image_limit_and_account_quota(user, ctx):
    p = user.project()
    for i in range(ctx.settings.max_images_per_project):
        assert user.init_upload(p["id"], "image", png_bytes(), "image/png", "front").status_code == 201, i
    r = user.init_upload(p["id"], "image", png_bytes(), "image/png", "front")
    assert r.status_code == 409 and r.json()["code"] == "image_limit"
    p2 = user.project("Second")
    big = ctx.settings.max_video_bytes
    assert user.post("/media/uploads/init", {"project_id": p2["id"], "kind": "video", "filename": "a.mp4",
                                             "mime": "video/mp4", "size": big}).status_code == 201
    assert user.post("/media/uploads/init", {"project_id": p2["id"], "kind": "video", "filename": "b.mp4",
                                             "mime": "video/mp4", "size": big}).status_code == 201
    r = user.post("/media/uploads/init", {"project_id": p2["id"], "kind": "video", "filename": "c.mp4",
                                          "mime": "video/mp4", "size": big})
    assert r.status_code == 409 and r.json()["code"] == "quota_exceeded"
    usage = user.get("/media/usage").json()
    assert usage["pending_bytes"] >= 2 * big and usage["limit_bytes"] == ctx.settings.max_account_bytes


def test_concurrent_reservations_respect_quota(app, ctx):
    """Two parallel inits that each fit but together exceed the allowance: exactly one wins (row lock)."""
    api = Api(TestClient(app, base_url="http://localhost:3004"))
    api.register("race@example.com")
    p = api.project()
    size = ctx.settings.max_video_bytes
    ctx.settings.max_account_bytes = int(size * 1.5)
    results: list[int] = []

    def go():
        c = Api(TestClient(app, base_url="http://localhost:3004"))
        c.c.cookies = api.c.cookies
        c.csrf = api.csrf
        r = c.post("/media/uploads/init", {"project_id": p["id"], "kind": "video", "filename": "v.mp4",
                                           "mime": "video/mp4", "size": size})
        results.append(r.status_code)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [201, 409]


def test_referenced_asset_cannot_be_deleted_until_resolved(user, ctx):
    p = user.project()
    video = ready_video(user, p["id"], ctx)
    ch = user.connect_demo_channel()
    s = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"])).json()
    r = user.delete(f"/media/{video['id']}")
    assert r.status_code == 409 and r.json()["code"] == "asset_in_use"
    assert user.delete(f"/projects/{p['id']}").status_code == 409
    assert user.post(f"/schedules/{s['id']}/cancel").json()["state"] == "cancelled"
    assert user.delete(f"/media/{video['id']}").status_code == 204
    Worker(ctx, "cleanup").run_once(5)
    with ctx.factory() as db:
        row = db.get(MediaAsset, video["id"])
        assert row.state == "deleted"
        assert not (ctx.settings.storage_dir / row.storage_key).exists()
        assert db.scalar(select(PublishJob).where(PublishJob.job_type == "storage_cleanup")).state == "succeeded"
    # Historical schedule metadata is kept.
    assert user.get(f"/schedules/{s['id']}").json()["title"] == "Aurora lamp — launch"


def test_project_crud_versioning_and_delete(user):
    p = user.project("Lamp")
    r = user.patch(f"/projects/{p['id']}", {"name": "Lamp v2", "version": p["version"]})
    assert r.status_code == 200 and r.json()["version"] == p["version"] + 1
    stale = user.patch(f"/projects/{p['id']}", {"name": "Lamp v3", "version": p["version"]})
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    assert user.get("/projects", params={"q": "v2"}).json()["items"][0]["name"] == "Lamp v2"
    assert user.delete(f"/projects/{p['id']}").status_code == 204
    assert user.get(f"/projects/{p['id']}").status_code == 404


def test_abort_upload(user, ctx):
    p = user.project()
    init = user.init_upload(p["id"], "image", png_bytes(), "image/png", "front").json()
    user.put_blob(init["upload"], png_bytes())
    assert user.post(f"/media/uploads/{init['asset']['id']}/abort").status_code == 204
    assert user.get(f"/media/{init['asset']['id']}").status_code == 404
    assert not list(Path(ctx.settings.storage_dir).rglob("*.png"))


def test_storage_keys_reject_traversal():
    good = "users/" + "0" * 8 + "-0000-0000-0000-" + "0" * 12
    with pytest.raises(ValueError):
        check_key("../../etc/passwd")
    with pytest.raises(ValueError):
        check_key(good + "/projects/x/../y/original.png")


def test_blob_cors_only_for_allowed_origin(user):
    p = user.project()
    init = user.init_upload(p["id"], "image", png_bytes(), "image/png", "front").json()
    url = init["upload"]["url"]
    ok = user.c.options(url, headers={"Origin": "http://localhost:3004", "Access-Control-Request-Method": "PUT"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3004"
    bad = user.c.options(url, headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "PUT"})
    assert "access-control-allow-origin" not in bad.headers


def test_range_requests_for_video_preview(user, ctx):
    p = user.project()
    video = ready_video(user, p["id"], ctx)
    url = user.get(f"/media/{video['id']}/preview").json()["url"]
    r = user.c.get(url, headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    assert r.headers["content-range"].startswith("bytes 0-99/")
