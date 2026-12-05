"""Regression tests for API details the web UI depends on (found while building and browser-testing the UI)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import update

from publishing_studio.context import build_context
from publishing_studio.main import create_app
from publishing_studio.models import Schedule

from .conftest import make_settings
from .helpers import PASSWORD, Api, ready_video

P = "/api/publishing/v1"


def test_meta_lists_youtube_categories_and_photo_angles(client):
    meta = client.get(f"{P}/meta").json()
    assert meta["categories"]["26"] == "Howto & Style"
    assert meta["categories"]["22"] == "People & Blogs"
    assert {"front", "back", "left", "right", "top", "detail", "in-use"} <= set(meta["angles"])
    assert meta["simulated"] is True and meta["real_uploads_enabled"] is False


def test_media_detail_names_its_project_and_schedules(user, ctx):
    p = user.project("Aurora Desk Lamp")
    video = ready_video(user, p["id"], ctx)
    ch = user.connect_demo_channel()
    s = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"])).json()
    detail = user.get(f"/media/{video['id']}").json()
    assert detail["project_name"] == "Aurora Desk Lamp"
    assert [x["id"] for x in detail["schedules"]] == [s["id"]]


def test_group_filter_is_applied_before_the_limit(user, ctx):
    """A SQL LIMIT applied before the derived group filter hid later 'scheduled' rows behind earlier cancelled ones."""
    p = user.project()
    video = ready_video(user, p["id"], ctx)
    ch = user.connect_demo_channel()
    for t, when in (("early-1", "2026-12-05T15:00"), ("early-2", "2026-12-05T16:00")):
        s = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"], title=t, confirm_repeat=True,
                                                    local_time=when)).json()
        assert user.post(f"/schedules/{s['id']}/cancel").status_code == 200
    keep = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"], title="keep", confirm_repeat=True,
                                                   local_time="2026-12-07T15:00")).json()
    only = user.get("/schedules", params={"group": "scheduled", "limit": 1}).json()["items"]
    assert [x["id"] for x in only] == [keep["id"]]
    cancelled = user.get("/schedules", params={"group": "cancelled", "limit": 5}).json()["items"]
    assert [x["title"] for x in cancelled] == ["early-1", "early-2"]


def test_disconnect_impact_separates_in_flight_uploads(user, ctx):
    p = user.project()
    video = ready_video(user, p["id"], ctx)
    ch = user.connect_demo_channel()
    waiting = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"], title="waiting")).json()
    moving = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"], title="moving",
                                                     confirm_repeat=True, local_time="2026-12-06T15:00")).json()
    with ctx.factory() as db:  # simulate the worker holding the second one mid-upload
        db.execute(update(Schedule).where(Schedule.id == moving["id"]).values(state="uploading"))
        db.commit()
    impact = user.get(f"/channels/{ch['id']}/impact").json()
    assert [i["id"] for i in impact["local_only"]] == [waiting["id"]]
    assert [i["id"] for i in impact["in_flight"]] == [moving["id"]]


def test_registration_limit_is_configurable(tmp_path, database_url, clock, engine):
    settings = make_settings(tmp_path, database_url, register_per_hour=2)
    api = Api(TestClient(create_app(build_context(settings, clock=clock, engine=engine)),
                         base_url="http://localhost:3004"))
    codes = []
    for i in range(3):
        api.c.cookies.clear()
        api.refresh_csrf()
        codes.append(api.post("/auth/register", {"email": f"limit-{i}@example.com", "password": PASSWORD,
                                                  "display_name": "Limit", "timezone": "Asia/Karachi"}).status_code)
    assert codes == [201, 201, 429]
