"""Worker: durable claims, fencing, resumable upload recovery, every fault path, native scheduling,
cancel/disarm, remote edits, races, restart and account cleanup. All against real PostgreSQL."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select

from publishing_studio.models import (
    PublishAttempt,
    PublishJob,
    Schedule,
    SimRemoteVideo,
    SimUploadSession,
    User,
    YouTubeConnection,
)
from publishing_studio.worker.engine import LeaseLost, Worker

from .helpers import PASSWORD, P, jpeg_bytes, ready_video

T10 = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)  # 15:00 Asia/Karachi


class Crash(BaseException):
    """Simulates the worker process dying mid-step (not caught by run_claim)."""


@pytest.fixture
def world(user, ctx):
    p = user.project()
    video = ready_video(user, p["id"], ctx, size=700_000)  # 3 chunks of 256 KiB
    ch = user.connect_demo_channel()
    return user, p, video, ch


def job_of(ctx, sid) -> PublishJob:
    with ctx.factory() as db:
        return db.scalar(select(PublishJob).where(PublishJob.schedule_id == sid))


def sched_of(ctx, sid) -> Schedule:
    with ctx.factory() as db:
        return db.get(Schedule, sid)


def videos(ctx) -> list[SimRemoteVideo]:
    with ctx.factory() as db:
        return list(db.scalars(select(SimRemoteVideo)))


def drive(ctx, clock, worker: Worker, until, max_steps: int = 80) -> None:
    """Run the worker, jumping the fake clock to the next due job when idle."""
    for _ in range(max_steps):
        if until():
            return
        if worker.run_once(5) == 0:
            with ctx.factory() as db:
                nxt = db.scalar(select(func.min(PublishJob.run_after)).where(PublishJob.state == "queued"))
            if nxt is None:
                break
            clock.set(max(nxt, clock.now()) + timedelta(milliseconds=1))
    assert until(), "condition not reached"


def state_is(ctx, sid, *states):
    return lambda: sched_of(ctx, sid).state in states


def create(api, p, video, ch, **over) -> dict:
    r = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"], **over))
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------------------------- pipelines
def test_private_upload_at_scheduled_time_with_browser_closed(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    api.c.close()  # the browser is gone; only the worker + DB matter now
    worker = Worker(ctx, "w1")
    assert worker.run_once() == 0  # not due yet (scheduled 10:00 UTC, clock 09:00)
    clock.set(T10)
    drive(ctx, clock, worker, state_is(ctx, s["id"], "completed"))
    final = sched_of(ctx, s["id"])
    assert final.provider_video_id.startswith("SIM-") and final.observed_privacy == "private"
    assert final.upload_started_at >= T10 and final.uploaded_at and final.completed_at
    assert final.verified_visible_at is None  # private: never "visible"
    vids = videos(ctx)
    assert len(vids) == 1 and vids[0].privacy_status == "private" and vids[0].size_bytes == 700_000
    job = job_of(ctx, s["id"])
    assert job.state == "succeeded" and job.stage == "done" and job.resumable_uri_enc is None
    with ctx.factory() as db:
        stages = [a.stage for a in db.scalars(select(PublishAttempt).where(PublishAttempt.job_id == job.id)
                                              .order_by(PublishAttempt.started_at))]
    assert stages[0] == "upload" and "processing" in stages and stages[-1] == "release"


def test_public_upload_at_time_with_thumbnail_is_published(world, ctx, clock, user):
    api, p, video, ch = world
    thumb = api.upload(p["id"], "thumbnail", jpeg_bytes(1280, 720), "image/jpeg").json()
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True, thumbnail_id=thumb["id"])
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    detail = api.get(f"/schedules/{s['id']}").json()
    assert detail["status_label"] == "Published" and detail["observed"]["privacy"] == "public"
    assert detail["thumbnail_status"] == "set" and detail["timestamps"]["verified_visible_at"]
    assert detail["youtube_url"] is None  # simulated: no fake YouTube link
    assert videos(ctx)[0].thumbnail_set is True
    tl = [e["type"] for e in api.get(f"/schedules/{s['id']}/events").json()["events"]]
    for expected in ("schedule.created", "schedule.approved", "schedule.upload_started", "schedule.uploaded",
                     "schedule.processed", "schedule.thumbnail_set", "schedule.completed"):
        assert expected in tl


def test_unlisted_label(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="unlisted")
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert api.get(f"/schedules/{s['id']}").json()["status_label"] == "Uploaded — unlisted"


def test_native_scheduled_release_survives_worker_restart(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True,
               release_strategy="publish_at_time", local_time="2026-12-05T16:00")  # 11:00 UTC
    assert s["upload_after_utc"].startswith("2026-12-05T10:30")
    clock.set(datetime(2026, 12, 5, 10, 30, tzinfo=UTC))
    drive(ctx, clock, Worker(ctx, "before-restart"), state_is(ctx, s["id"], "armed"))
    armed = sched_of(ctx, s["id"])
    assert armed.remote_scheduled_at == datetime(2026, 12, 5, 11, 0, tzinfo=UTC)
    assert armed.observed_privacy == "private" and armed.observed_publish_at == armed.remote_scheduled_at
    assert clock.now() < armed.remote_scheduled_at  # armed BEFORE the release time, never a past publishAt
    assert videos(ctx)[0].privacy_status == "private"
    # Worker "dies"; YouTube's native schedule still releases the video. A new worker verifies afterwards.
    clock.set(datetime(2026, 12, 5, 11, 2, tzinfo=UTC))
    assert videos(ctx)[0].privacy_status == "private"  # (lazy sim) — readback below applies the release
    drive(ctx, clock, Worker(ctx, "after-restart"), state_is(ctx, s["id"], "completed"))
    done = sched_of(ctx, s["id"])
    assert done.observed_privacy == "public" and done.verified_visible_at >= done.remote_scheduled_at


def test_cannot_arm_after_requested_time(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True,
               release_strategy="publish_at_time", local_time="2026-12-05T16:00")
    clock.set(datetime(2026, 12, 5, 10, 59, 30, tzinfo=UTC))  # worker starts just before the release
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "needs_review"))
    final = sched_of(ctx, s["id"])
    assert final.review_reason == "missed_publish_time"
    assert videos(ctx)[0].publish_at is None and videos(ctx)[0].privacy_status == "private"


# ------------------------------------------------------------------------------------- recovery
def test_two_workers_never_claim_the_same_job(world, ctx, clock):
    api, p, video, ch = world
    for i in range(6):
        create(api, p, video, ch, confirm_repeat=True, local_time=f"2026-12-05T1{5 + i % 4}:3{i}")
    clock.set(datetime(2026, 12, 6, tzinfo=UTC))
    barrier = threading.Barrier(3)
    claimed: list = []

    def go(n):
        w = Worker(ctx, f"w{n}")
        barrier.wait()
        claimed.extend(c.job_id for c in w.claim(limit=6))

    threads = [threading.Thread(target=go, args=(n,)) for n in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Per-channel serialisation: only one upload per channel may run at a time; never a double claim.
    assert len(claimed) == len(set(claimed)) >= 1
    with ctx.factory() as db:
        running = db.scalar(select(func.count()).select_from(PublishJob).where(PublishJob.state == "running"))
    assert running == len(claimed) == 1


def test_crash_mid_upload_resumes_same_session_without_duplicate(world, ctx, clock, monkeypatch):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    clock.set(T10)
    original = ctx.youtube.upload_chunk
    calls = {"n": 0}

    def dying(*a, **kw):
        calls["n"] += 1
        result = original(*a, **kw)
        if calls["n"] == 2:
            raise Crash()  # process killed after the 2nd chunk reached YouTube, before we recorded it
        return result

    monkeypatch.setattr(ctx.youtube, "upload_chunk", dying)
    a = Worker(ctx, "A")
    claim = a.claim()[0]
    with pytest.raises(Crash):
        a.run_claim(claim)
    job = job_of(ctx, s["id"])
    assert job.state == "running" and job.resumable_uri_enc and job.confirmed_offset == 256 * 1024
    monkeypatch.setattr(ctx.youtube, "upload_chunk", original)
    b = Worker(ctx, "B")
    assert b.claim() == []  # lease still valid: B must not touch it
    clock.advance(seconds=ctx.settings.worker_lease_seconds + 1)
    drive(ctx, clock, b, state_is(ctx, s["id"], "completed"))
    with ctx.factory() as db:
        sessions = db.scalar(select(func.count()).select_from(SimUploadSession))
        reasons = [r for r in db.scalars(select(PublishAttempt.reason)) if r]
    assert sessions == 1 and len(videos(ctx)) == 1  # resumed the persisted session; no second insert
    assert any("lease recovered" in r for r in reasons)
    # A stale writer from the dead lease is fenced out.
    with pytest.raises(LeaseLost):
        with a.fenced(claim):
            pass


@pytest.mark.parametrize("fault,event", [("network_drop", "schedule.upload_resumed"),
                                         ("lost_final_response", "schedule.upload_resumed")])
def test_interrupted_uploads_reconcile_without_duplicates(world, ctx, clock, fault, event):
    api, p, video, ch = world
    s = create(api, p, video, ch, demo_fault=fault)
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert len(videos(ctx)) == 1
    assert event in [e["type"] for e in api.get(f"/schedules/{s['id']}/events").json()["events"]]


def test_network_drop_on_a_single_chunk_upload_resumes_from_zero(user, ctx, clock):
    """Found in the browser demo: a file smaller than one chunk never triggered the drop, so nothing was resumed."""
    p = user.project()
    small = ready_video(user, p["id"], ctx, size=120_000)  # one (final) chunk
    ch = user.connect_demo_channel()
    s = create(user, p, small, ch, demo_fault="network_drop")
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert len(videos(ctx)) == 1
    with ctx.factory() as db:
        session = db.scalars(select(SimUploadSession).where(SimUploadSession.fault == "network_drop")).one()
        assert session.fault_fired and session.received == session.total
    assert "schedule.upload_resumed" in [e["type"] for e in user.get(f"/schedules/{s['id']}/events").json()["events"]]


def test_ambiguous_upload_held_for_review_then_linked(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, demo_fault="ambiguous_final")
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "needs_review"))
    detail = api.get(f"/schedules/{s['id']}").json()
    assert detail["review_reason"] == "ambiguous_upload" and detail["provider_video_id"] is None
    assert "retry" in detail["actions"] and "reconcile" in detail["actions"]
    r = api.post(f"/schedules/{s['id']}/retry", {})
    assert r.status_code == 409 and r.json()["code"] == "confirm_new_upload_required"
    # The user finds the video in YouTube Studio and links it: no re-upload.
    found = videos(ctx)[0].id
    r = api.post(f"/schedules/{s['id']}/reconcile", {"video_id": found})
    assert r.status_code == 200, r.text
    drive(ctx, clock, Worker(ctx, "w2"), state_is(ctx, s["id"], "completed"))
    assert len(videos(ctx)) == 1 and sched_of(ctx, s["id"]).provider_video_id == found


def test_transient_error_retries_with_backoff(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, demo_fault="transient_once")
    clock.set(T10)
    w = Worker(ctx, "w")
    w.run_once()
    assert sched_of(ctx, s["id"]).state == "retry_wait"
    assert job_of(ctx, s["id"]).last_error_code == "http_503"
    drive(ctx, clock, w, state_is(ctx, s["id"], "completed"))
    attempts = api.get(f"/schedules/{s['id']}/events").json()["attempts"]
    assert any(a["outcome"] == "retry" and a["http_status"] == 503 for a in attempts)
    assert len(videos(ctx)) == 1


def test_quota_exhaustion_waits_for_pacific_reset(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, demo_fault="quota_exceeded")
    clock.set(T10)
    Worker(ctx, "w").run_once()
    job = job_of(ctx, s["id"])
    assert sched_of(ctx, s["id"]).state == "retry_wait" and job.last_error_code == "uploadLimitExceeded"
    assert job.run_after == datetime(2026, 12, 6, 8, 5, tzinfo=UTC)  # 00:05 America/Los_Angeles
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))


def test_permanent_and_processing_failures(world, ctx, clock):
    api, p, video, ch = world
    bad = create(api, p, video, ch, demo_fault="invalid_metadata")
    proc = create(api, p, video, ch, demo_fault="processing_failed", confirm_repeat=True,
                  local_time="2026-12-05T15:05")
    clock.set(T10 + timedelta(minutes=5))
    drive(ctx, clock, Worker(ctx, "w"), lambda: sched_of(ctx, bad["id"]).state == "failed"
          and sched_of(ctx, proc["id"]).state == "failed")
    assert sched_of(ctx, bad["id"]).last_error_code == "invalidTitle"
    assert sched_of(ctx, proc["id"]).last_error_code == "processing_failed"
    dash = api.get("/dashboard").json()
    assert dash["counts"]["failed"] == 2 and dash["success_rate"]["finished"] == 2


def test_thumbnail_refusal_blocks_public_release_until_decided(world, ctx, clock):
    api, p, video, ch = world
    thumb = api.upload(p["id"], "thumbnail", jpeg_bytes(1280, 720), "image/jpeg").json()
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True, thumbnail_id=thumb["id"],
               demo_fault="thumbnail_rejected")
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "needs_review"))
    detail = api.get(f"/schedules/{s['id']}").json()
    assert detail["review_reason"] == "thumbnail_failed" and detail["thumbnail_status"] == "failed"
    assert videos(ctx)[0].privacy_status == "private"  # not released
    assert api.post(f"/schedules/{s['id']}/accept-default-thumbnail").status_code == 200
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert sched_of(ctx, s["id"]).thumbnail_status == "accepted_default"
    assert videos(ctx)[0].privacy_status == "public"


def test_revoked_authorization_pauses_then_resumes_after_reconnect(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    api.post(f"/channels/{ch['id']}/simulate-revoke")
    clock.set(T10)
    Worker(ctx, "w").run_once()
    assert sched_of(ctx, s["id"]).state == "needs_reconnect"
    assert job_of(ctx, s["id"]).state == "blocked"
    assert api.post(f"/schedules/{s['id']}/retry", {}).json()["code"] == "reconnect_first"
    r = api.post(f"/channels/{ch['id']}/reconnect")
    state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
    cb = api.c.get(f"{P}/channels/youtube/callback", params={"state": state, "code": "sim-code.product-lab.n"},
                   follow_redirects=False)
    assert "resumed=1" in cb.headers["location"]
    assert sched_of(ctx, s["id"]).state == "scheduled"
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))


def test_late_public_job_is_held_not_published(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True)
    clock.set(T10 + timedelta(minutes=ctx.settings.late_grace_minutes + 30))  # worker was offline
    Worker(ctx, "w").run_once()
    assert sched_of(ctx, s["id"]).review_reason == "missed_window" and videos(ctx) == []
    r = api.post(f"/schedules/{s['id']}/retry", {})
    assert r.status_code == 409 and r.json()["code"] == "confirm_publish_now_required"
    assert api.post(f"/schedules/{s['id']}/retry", {"confirm_publish_now": True}).status_code == 200
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert sched_of(ctx, s["id"]).observed_privacy == "public"


def test_late_private_job_still_uploads(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    clock.set(T10 + timedelta(hours=5))
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))


def test_known_video_id_is_never_reinserted(world, ctx, clock, monkeypatch):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    clock.set(T10)
    drive(ctx, clock, Worker(ctx, "w"), lambda: sched_of(ctx, s["id"]).provider_video_id is not None)
    with ctx.factory() as db:  # force the job back to 'upload' as a buggy/raced path might
        job = db.scalar(select(PublishJob).where(PublishJob.schedule_id == s["id"]))
        job.stage, job.state = "upload", "queued"
        db.commit()

    def boom(*a, **k):
        raise AssertionError("start_upload must not be called once a video ID is known")

    monkeypatch.setattr(ctx.youtube, "start_upload", boom)
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert len(videos(ctx)) == 1


# --------------------------------------------------------------------------------- cancel & edit
def test_cancel_while_uploading_stops_at_safe_point(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    clock.set(T10)
    w = Worker(ctx, "w")
    claim = w.claim()[0]
    r = api.post(f"/schedules/{s['id']}/cancel")
    assert r.json()["state"] == "cancel_requested" and r.json()["status_label"] == "Cancellation pending"
    w.run_claim(claim)
    final = sched_of(ctx, s["id"])
    assert final.state == "cancelled" and final.provider_video_id is None and videos(ctx) == []


def test_cancel_armed_release_disarms_and_verifies(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True,
               release_strategy="publish_at_time", local_time="2026-12-05T16:00")
    clock.set(datetime(2026, 12, 5, 10, 30, tzinfo=UTC))
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "armed"))
    r = api.post(f"/schedules/{s['id']}/cancel")
    assert r.json()["state"] == "cancel_requested" and r.json()["current_stage"] == "disarm"
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "cancelled"))
    v = videos(ctx)[0]
    assert v.privacy_status == "private" and v.publish_at is None
    clock.set(datetime(2026, 12, 5, 12, 0, tzinfo=UTC))
    assert api.post(f"/schedules/{s['id']}/reconcile", {}).json()["observed"]["privacy"] == "private"
    assert "verified" in sched_of(ctx, s["id"]).last_error_message


def test_edit_armed_release_applies_remotely_with_readback(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True,
               release_strategy="publish_at_time", local_time="2026-12-05T16:00")
    clock.set(datetime(2026, 12, 5, 10, 30, tzinfo=UTC))
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "armed"))
    cur = api.get(f"/schedules/{s['id']}").json()
    locked = api.patch(f"/schedules/{s['id']}", {"version": cur["version"], "video_id": video["id"]})
    assert locked.status_code == 409 and locked.json()["code"] == "remote_locked"
    r = api.patch(f"/schedules/{s['id']}", {"version": cur["version"], "title": "Launch day!",
                                            "local_time": "2026-12-05T18:00"})
    assert r.status_code == 200 and r.json()["pending_changes"]["title"] == "Launch day!"
    assert r.json()["title"] == "Aurora lamp — launch"  # not committed until YouTube confirms
    drive(ctx, clock, Worker(ctx, "w"), lambda: sched_of(ctx, s["id"]).pending_changes is None)
    after = sched_of(ctx, s["id"])
    assert after.title == "Launch day!" and after.scheduled_at_utc == datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    assert videos(ctx)[0].publish_at == after.scheduled_at_utc and videos(ctx)[0].title == "Launch day!"
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "completed"))
    assert sched_of(ctx, s["id"]).verified_visible_at >= datetime(2026, 12, 5, 13, 0, tzinfo=UTC)


def test_cancel_vs_claim_race_is_consistent(world, ctx, clock):
    """Whichever wins (worker claim or user cancel), the outcome is a clean cancel and nothing reaches YouTube."""
    api, p, video, ch = world
    ids = []
    for i in range(6):
        sid = create(api, p, video, ch, confirm_repeat=True, local_time=f"2026-12-05T{15 + i}:00")["id"]
        ids.append(sid)
        clock.set(T10 + timedelta(hours=i))
        w = Worker(ctx, f"w{i}")
        results: dict = {}
        barrier = threading.Barrier(2)

        def do_claim(w=w, results=results, barrier=barrier):
            barrier.wait()
            results["claims"] = w.claim()

        def do_cancel(target=sid, results=results, barrier=barrier):
            barrier.wait()
            results["cancel"] = api.post(f"/schedules/{target}/cancel")

        threads = [threading.Thread(target=do_claim), threading.Thread(target=do_cancel)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results["cancel"].status_code == 200, results["cancel"].text
        for c in results["claims"]:
            w.run_claim(c)
        drive(ctx, clock, Worker(ctx, "drain"), state_is(ctx, sid, "cancelled", "completed"))
        assert sched_of(ctx, sid).state == "cancelled", sid
    assert all(sched_of(ctx, sid).provider_video_id is None for sid in ids)
    assert videos(ctx) == []


def test_reschedule_vs_claim_race(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    clock.set(T10)
    w = Worker(ctx, "w")
    claims = w.claim()
    cur = api.get(f"/schedules/{s['id']}").json()
    r = api.patch(f"/schedules/{s['id']}", {"version": cur["version"], "local_time": "2026-12-06T09:00"})
    assert r.status_code == 409 and r.json()["code"] == "job_running"  # never edits a claimed job
    for c in claims:
        w.run_claim(c)


def test_disconnect_rules_for_in_flight_and_armed(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True,
               release_strategy="publish_at_time", local_time="2026-12-05T16:00")
    clock.set(datetime(2026, 12, 5, 10, 30, tzinfo=UTC))
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "armed"))
    r = api.delete(f"/channels/{ch['id']}", {"acknowledge_armed": False})
    assert r.status_code == 409 and r.json()["code"] == "armed_releases"
    r = api.delete(f"/channels/{ch['id']}", {"acknowledge_armed": True})
    assert r.status_code == 200 and r.json()["armed_left_on_youtube"] == 1
    detail = api.get(f"/schedules/{s['id']}").json()
    assert detail["state"] == "cancelled" and "NOT cancelled remotely" in detail["last_error_message"]


def test_worker_heartbeat_reported_on_dashboard(world, ctx, clock):
    api, *_ = world
    w = Worker(ctx, "hb")
    w.heartbeat()
    assert api.get("/dashboard").json()["worker"]["status"] == "online"
    clock.advance(seconds=ctx.settings.heartbeat_stale_seconds + 5)
    assert api.get("/dashboard").json()["worker"]["status"] == "stale"
    w.heartbeat(stopped=True)
    assert api.get("/health/ready").json()["checks"]["worker"] == "stopped"


def test_real_uploads_disabled_holds_jobs(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch)
    clock.set(T10)
    ctx.settings.mode = "live"
    try:
        Worker(ctx, "w").run_once()
    finally:
        ctx.settings.mode = "demo"
    assert sched_of(ctx, s["id"]).review_reason == "real_uploads_disabled" and videos(ctx) == []


def test_processing_timeout(world, ctx, clock):
    api, p, video, ch = world
    ctx.youtube.processing_seconds = 10_000_000
    s = create(api, p, video, ch)
    clock.set(T10)
    w = Worker(ctx, "w")
    drive(ctx, clock, w, lambda: sched_of(ctx, s["id"]).state == "processing")
    clock.advance(minutes=ctx.settings.processing_timeout_minutes + 1)
    drive(ctx, clock, w, state_is(ctx, s["id"], "needs_review"))
    assert sched_of(ctx, s["id"]).review_reason == "processing_timeout"


def test_account_deletion_disarms_and_purges(world, ctx, clock):
    api, p, video, ch = world
    s = create(api, p, video, ch, target_visibility="public", confirm_public=True,
               release_strategy="publish_at_time", local_time="2026-12-05T16:00")
    clock.set(datetime(2026, 12, 5, 10, 30, tzinfo=UTC))
    drive(ctx, clock, Worker(ctx, "w"), state_is(ctx, s["id"], "armed"))
    r = api.delete("/auth/account", {"password": PASSWORD, "confirm": "DELETE MY ACCOUNT"})
    assert r.status_code == 202
    uid = api.user["id"]

    def gone():
        with ctx.factory() as db:
            return db.get(User, uid) is None

    drive(ctx, clock, Worker(ctx, "cleanup"), gone)
    v = videos(ctx)[0]
    assert v.privacy_status == "private" and v.publish_at is None  # disarmed before deletion
    assert not [f for f in ctx.settings.storage_dir.rglob("*") if f.is_file()]
    with ctx.factory() as db:
        assert db.scalar(select(func.count()).select_from(YouTubeConnection)) == 0
        assert db.scalar(select(func.count()).select_from(Schedule)) == 0
