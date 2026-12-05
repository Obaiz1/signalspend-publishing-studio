"""Schedule validation, time conversion, idempotency, edit/cancel/delete semantics, state machine."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from publishing_studio.errors import Invalid
from publishing_studio.schedules import state as S
from publishing_studio.schedules.timeutil import to_utc

from .helpers import new_key, ready_video


@pytest.fixture
def setup(user, ctx):
    p = user.project()
    video = ready_video(user, p["id"], ctx)
    ch = user.connect_demo_channel()
    return user, p, video, ch


# --------------------------------------------------------------------------------------- time
def test_karachi_conversion_and_dst():
    assert to_utc("2026-12-05T18:30", "Asia/Karachi") == datetime(2026, 12, 5, 13, 30, tzinfo=UTC)
    # New York spring-forward gap (02:30 does not exist on 2027-03-14).
    with pytest.raises(Invalid) as gap:
        to_utc("2027-03-14T02:30", "America/New_York")
    assert gap.value.code == "nonexistent_local_time"
    # Fall-back fold (01:30 happens twice on 2026-11-01) needs an explicit choice.
    with pytest.raises(Invalid) as fold:
        to_utc("2026-11-01T01:30", "America/New_York")
    assert fold.value.code == "ambiguous_local_time"
    assert to_utc("2026-11-01T01:30", "America/New_York", 0) == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert to_utc("2026-11-01T01:30", "America/New_York", 1) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    with pytest.raises(Invalid):
        to_utc("2026-12-05T18:30+05:00", "Asia/Karachi")
    with pytest.raises(Invalid):
        to_utc("tomorrow", "Asia/Karachi")


def test_create_private_schedule_shows_utc_and_local(setup):
    api, p, video, ch = setup
    r = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"], local_time="2026-12-05T18:30"))
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["state"] == "scheduled" and s["status_label"] == "Scheduled"
    assert s["scheduled_at_utc"].startswith("2026-12-05T13:30") and s["local_time"] == "2026-12-05T18:30"
    assert s["timezone"] == "Asia/Karachi" and s["simulated"] is True and s["youtube_url"] is None
    assert s["job"]["stage"] == "upload" and s["job"]["state"] == "queued"
    assert set(s["actions"]) >= {"edit", "cancel", "delete"}


def test_validation_rules(setup, ctx):
    api, p, video, ch = setup
    base = api.schedule_body(p["id"], video["id"], ch["id"])
    cases = [
        ({"local_time": "2026-12-05T13:00"}, "local_time"),  # past (clock is 14:00 Karachi)
        ({"title": ""}, "title"),
        ({"title": "x" * 101}, "title"),
        ({"title": "Buy <now>"}, "title"),
        ({"description": "é" * 2600}, "description"),
        ({"tags": [f"tag{i}" + "t" * 85 for i in range(7)]}, "tags"),
        ({"category_id": "999"}, "category_id"),
        ({"made_for_kids": None}, "made_for_kids"),
        ({"contains_synthetic_media": None}, "contains_synthetic_media"),
        ({"confirm_rights": False}, "confirm_rights"),
        ({"target_visibility": "public"}, "confirm_public"),
        ({"target_visibility": "unlisted", "release_strategy": "publish_at_time"}, "release_strategy"),
        ({"target_visibility": "public", "release_strategy": "publish_at_time", "confirm_public": True,
          "local_time": "2026-12-05T14:10"}, "local_time"),  # less than 30 min lead
        ({"demo_fault": "nonsense"}, "demo_fault"),
        ({"default_language": "english!"}, "default_language"),
    ]
    for override, field in cases:
        r = api.create_schedule({**base, **override})
        assert r.status_code == 422, (override, r.text)
        assert field in r.json()["field_errors"], (override, r.json())
    assert api.post("/schedules", base).status_code == 422  # missing Idempotency-Key


def test_cross_tenant_references_are_refused(setup, other, ctx):
    api, p, video, ch = setup
    op = other.project()
    other_video = ready_video(other, op["id"], ctx)
    other_ch = other.connect_demo_channel("studio-two")
    assert api.create_schedule(api.schedule_body(p["id"], other_video["id"], ch["id"])).status_code == 404
    assert api.create_schedule(api.schedule_body(p["id"], video["id"], other_ch["id"])).status_code == 404
    assert api.create_schedule(api.schedule_body(op["id"], video["id"], ch["id"])).status_code == 404
    s = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"])).json()
    for call in (lambda: other.get(f"/schedules/{s['id']}"), lambda: other.post(f"/schedules/{s['id']}/cancel"),
                 lambda: other.delete(f"/schedules/{s['id']}"),
                 lambda: other.patch(f"/schedules/{s['id']}", {"version": 1, "title": "x"}),
                 lambda: other.get(f"/schedules/{s['id']}/events")):
        assert call().status_code == 404
    assert other.get("/schedules").json()["items"] == []


def test_idempotency_and_repeat_confirmation(setup):
    api, p, video, ch = setup
    body = api.schedule_body(p["id"], video["id"], ch["id"])
    key = new_key()
    first = api.create_schedule(body, key)
    again = api.create_schedule(body, key)
    assert first.status_code == 201 and again.status_code == 200 and first.json()["id"] == again.json()["id"]
    reused = api.create_schedule({**body, "title": "Different"}, key)
    assert reused.status_code == 409 and reused.json()["code"] == "idempotency_key_reused"
    dup = api.create_schedule({**body, "local_time": "2026-12-06T10:00"})
    assert dup.status_code == 409 and dup.json()["code"] == "repeat_requires_confirmation"
    ok = api.create_schedule({**body, "local_time": "2026-12-06T10:00", "confirm_repeat": True})
    assert ok.status_code == 201
    assert len(api.get("/schedules").json()["items"]) == 2


def test_draft_then_approve(setup):
    api, p, video, ch = setup
    d = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"], approve=False,
                                              confirm_rights=False)).json()
    assert d["state"] == "draft" and d["job"] is None and d["status_label"].startswith("Draft")
    r = api.post(f"/schedules/{d['id']}/approve", {"version": d["version"], "confirm_rights": False})
    assert r.status_code == 422
    r = api.post(f"/schedules/{d['id']}/approve", {"version": d["version"] + 5, "confirm_rights": True})
    assert r.status_code == 409
    r = api.post(f"/schedules/{d['id']}/approve", {"version": d["version"], "confirm_rights": True})
    assert r.status_code == 200 and r.json()["state"] == "scheduled"


def test_edit_reschedule_with_versions(setup):
    api, p, video, ch = setup
    s = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"])).json()
    r = api.patch(f"/schedules/{s['id']}", {"version": s["version"], "title": "New title",
                                            "local_time": "2026-12-07T09:15", "tags": ["a", "A", "b"]})
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["title"] == "New title" and e["tags"] == ["a", "b"] and e["version"] == s["version"] + 1
    assert e["scheduled_at_utc"].startswith("2026-12-07T04:15") and e["job"]["run_after"].startswith("2026-12-07T04:15")
    stale = api.patch(f"/schedules/{s['id']}", {"version": s["version"], "title": "Stale"})
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    past = api.patch(f"/schedules/{s['id']}", {"version": e["version"], "local_time": "2026-12-01T09:00"})
    assert past.status_code == 422
    pub = api.patch(f"/schedules/{s['id']}", {"version": e["version"], "target_visibility": "public"})
    assert pub.status_code == 422 and "confirm_public" in pub.json()["field_errors"]
    ok = api.patch(f"/schedules/{s['id']}", {"version": e["version"], "target_visibility": "public",
                                             "confirm_public": True})
    assert ok.status_code == 200 and ok.json()["target_visibility"] == "public"


def test_cancel_and_delete_semantics(setup):
    api, p, video, ch = setup
    s = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"])).json()
    c = api.post(f"/schedules/{s['id']}/cancel")
    assert c.status_code == 200 and c.json()["state"] == "cancelled" and c.json()["job"]["state"] == "cancelled"
    assert "before anything was sent" in c.json()["last_error_message"]
    assert api.post(f"/schedules/{s['id']}/cancel").json()["state"] == "cancelled"  # idempotent
    assert api.patch(f"/schedules/{s['id']}", {"version": c.json()["version"], "title": "x"}).status_code == 409
    assert api.delete(f"/schedules/{s['id']}").status_code == 204
    assert api.get(f"/schedules/{s['id']}").status_code == 404
    s2 = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"], confirm_repeat=True)).json()
    assert api.delete(f"/schedules/{s2['id']}").status_code == 204  # scheduled + unclaimed: cancel & archive
    events = [e["type"] for e in api.get("/activity").json()["items"]]
    assert "schedule.deleted" in events and "schedule.cancelled" in events


def test_dashboard_counts_are_derived(setup):
    api, p, video, ch = setup
    api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"]))
    d = api.create_schedule(api.schedule_body(p["id"], video["id"], ch["id"], approve=False, confirm_rights=False,
                                              confirm_repeat=True)).json()
    api.post(f"/schedules/{d['id']}/cancel")
    dash = api.get("/dashboard").json()
    assert dash["counts"]["scheduled"] == 1 and dash["counts"]["cancelled"] == 1
    assert dash["success_rate"] == {"succeeded": 0, "finished": 0, "percent": None}
    assert dash["worker"]["status"] == "never_seen" and dash["mode"] == "demo"
    assert dash["channels"][0]["simulated"] is True


# ------------------------------------------------------------------------------ state machine
def test_every_transition_is_explicitly_legal_or_illegal():
    legal = illegal = 0
    for src, dst in itertools.product(S.STATES, S.STATES):
        sched = SimpleNamespace(state=src)
        if dst in S.ALLOWED[src]:
            S.transition(sched, dst)
            assert sched.state == dst
            legal += 1
        else:
            with pytest.raises(S.IllegalTransition):
                S.transition(sched, dst)
            assert sched.state == src
            illegal += 1
    assert legal + illegal == len(S.STATES) ** 2
    assert not S.ALLOWED[S.COMPLETED] and not S.ALLOWED[S.CANCELLED]  # terminal
    assert S.SCHEDULED not in S.ALLOWED[S.PROCESSING]  # a known remote ID never returns to a fresh insert
    assert S.UPLOADING not in S.ALLOWED[S.ARMED] and S.UPLOADING not in S.ALLOWED[S.READY_REMOTE]


def test_display_never_claims_published_without_public_readback():
    for observed, target, label in (("public", "public", "Published"), ("unlisted", "unlisted",
                                    "Uploaded — unlisted"), ("private", "private", "Uploaded privately"),
                                    ("private", "public", "Uploaded privately")):
        s = SimpleNamespace(state=S.COMPLETED, observed_privacy=observed, target_visibility=target)
        assert S.display(s).label == label
    assert S.display(SimpleNamespace(state=S.ARMED)).label == "Release scheduled on YouTube"
    assert S.display(SimpleNamespace(state=S.CANCEL_REQUESTED)).label == "Cancellation pending"
