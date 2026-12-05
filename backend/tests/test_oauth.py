"""OAuth state/session binding, scopes, refresh tokens, encryption at rest, refresh races, reconnect."""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from publishing_studio.models import YouTubeConnection
from publishing_studio.youtube.provider import SCOPE_FORCE_SSL, ProviderError, TokenSet
from publishing_studio.youtube.service import ReconnectRequired, access_token

from .helpers import Api, P


def _start(api: Api) -> str:
    r = api.post("/channels/youtube/connect")
    assert r.status_code == 200
    return parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]


def _callback(api: Api, **params):
    return api.c.get(f"{P}/channels/youtube/callback", params=params, follow_redirects=False)


def _reason(resp) -> str:
    return parse_qs(urlparse(resp.headers["location"]).query)["reason"][0]


def test_connect_happy_path_and_no_secrets_exposed(user, ctx):
    ch = user.connect_demo_channel()
    assert ch["channel_title"].endswith("(simulated)") and ch["simulated"] is True
    assert ch["status"] == "active" and SCOPE_FORCE_SSL in ch["scopes"]
    listing = user.get("/channels").text
    assert "sim-rt." not in listing and "sim-at." not in listing and "token" not in listing.lower().replace(
        "tokens", "")
    with ctx.engine.connect() as conn:
        raw = conn.execute(text("select refresh_token_enc, access_token_enc from youtube_connections")).one()
    assert all(v.startswith("gAAAA") for v in raw)  # Fernet ciphertext at rest
    assert "sim-rt." not in raw[0]
    events = user.get("/activity").json()["items"]
    assert any(e["type"] == "channel.connected" for e in events)


def test_denied_consent(user):
    state = _start(user)
    r = _callback(user, state=state, error="access_denied")
    assert r.status_code == 303 and _reason(r) == "consent_denied"
    assert user.get("/channels").json()["items"] == []


def test_state_replay_expiry_and_garbage(user, clock):
    state = _start(user)
    assert "result=connected" in _callback(user, state=state, code="sim-code.product-lab.x").headers["location"]
    assert _reason(_callback(user, state=state, code="sim-code.product-lab.y")) == "state_replayed"
    assert _reason(_callback(user, state="made-up", code="sim-code.product-lab.y")) == "state_invalid"
    assert _reason(_callback(user, code="sim-code.product-lab.y")) == "state_missing"
    state2 = _start(user)
    clock.advance(minutes=11)
    assert _reason(_callback(user, state=state2, code="sim-code.studio-two.z")) == "state_expired"


def test_state_bound_to_the_browser_session(user, other, app):
    state = _start(user)
    # Another signed-in user (or an attacker who lured a victim) cannot complete it.
    assert _reason(_callback(other, state=state, code="sim-code.product-lab.x")) == "session_mismatch"
    anon = Api(TestClient(app, base_url="http://localhost:3004"))
    state2 = _start(user)
    assert _reason(_callback(anon, state=state2, code="sim-code.product-lab.x")) == "session_mismatch"
    assert user.get("/channels").json()["items"] == []
    assert other.get("/channels").json()["items"] == []


def test_partial_scopes_and_missing_refresh_token(user):
    assert _reason(_callback(user, state=_start(user), code="sim-code.partial.x")) == "partial_scopes"
    assert _reason(_callback(user, state=_start(user), code="sim-code.norefresh.x")) == "no_refresh_token"
    assert user.get("/channels").json()["items"] == []


def test_reconnect_must_be_same_channel(user):
    ch = user.connect_demo_channel("product-lab")
    r = user.post(f"/channels/{ch['id']}/reconnect")
    state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
    assert _reason(_callback(user, state=state, code="sim-code.studio-two.x")) == "wrong_channel"
    r = user.post(f"/channels/{ch['id']}/reconnect")
    state = parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]
    assert "result=connected" in _callback(user, state=state, code="sim-code.product-lab.x").headers["location"]
    assert [c["channel_id"] for c in user.get("/channels").json()["items"]] == ["SIM-CH-product-lab"]


def test_refresh_preserves_token_and_invalid_grant_requires_reconnect(user, ctx, clock):
    ch = user.connect_demo_channel()
    with ctx.factory() as db:
        before = db.get(YouTubeConnection, ch["id"]).refresh_token_enc
    clock.advance(hours=2)  # access token expired
    tok = access_token(ctx, ch["id"])
    assert tok.startswith("sim-at.")
    with ctx.factory() as db:
        conn = db.get(YouTubeConnection, ch["id"])
        assert ctx.vault.decrypt(conn.refresh_token_enc) == ctx.vault.decrypt(before)  # preserved (not returned)
    assert user.post(f"/channels/{ch['id']}/simulate-revoke").status_code == 200
    try:
        access_token(ctx, ch["id"])
        raise AssertionError("expected ReconnectRequired")
    except ReconnectRequired as exc:
        assert exc.code == "invalid_grant"
    assert user.get("/channels").json()["items"][0]["status"] == "reconnect_required"
    r = user.post(f"/channels/{ch['id']}/verify")
    assert r.json()["ok"] is False


def test_refresh_rotation_is_stored(user, ctx, clock):
    ch = user.connect_demo_channel()
    original = ctx.youtube.refresh

    def rotating(refresh_token):
        t = original(refresh_token)
        return TokenSet(t.access_token, "sim-rt.product-lab.rotated", t.expires_at, t.scopes)

    ctx.youtube.refresh = rotating
    clock.advance(hours=2)
    access_token(ctx, ch["id"])
    with ctx.factory() as db:
        assert ctx.vault.decrypt(db.get(YouTubeConnection, ch["id"]).refresh_token_enc) == "sim-rt.product-lab.rotated"


def test_concurrent_refresh_calls_provider_once(user, ctx, clock):
    ch = user.connect_demo_channel()
    original = ctx.youtube.refresh
    calls = []

    def slow_refresh(refresh_token):
        calls.append(1)
        time.sleep(0.3)
        return original(refresh_token)

    ctx.youtube.refresh = slow_refresh
    clock.advance(hours=2)
    tokens: list[str] = []
    threads = [threading.Thread(target=lambda: tokens.append(access_token(ctx, ch["id"]))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1 and len(set(tokens)) == 1


def test_transient_refresh_error_does_not_disconnect(user, ctx, clock):
    ch = user.connect_demo_channel()

    def broken(_):
        raise ProviderError("transient", "network", "down")

    ctx.youtube.refresh = broken
    clock.advance(hours=2)
    try:
        access_token(ctx, ch["id"])
    except ProviderError:
        pass
    assert user.get("/channels").json()["items"][0]["status"] == "active"


def test_disconnect_impact_and_cancels_local_schedules(user, ctx):
    from .helpers import ready_video

    p = user.project()
    video = ready_video(user, p["id"], ctx)
    ch = user.connect_demo_channel()
    s = user.create_schedule(user.schedule_body(p["id"], video["id"], ch["id"])).json()
    impact = user.get(f"/channels/{ch['id']}/impact").json()
    assert [i["id"] for i in impact["local_only"]] == [s["id"]]
    r = user.delete(f"/channels/{ch['id']}", {"acknowledge_armed": False})
    assert r.status_code == 200 and r.json()["cancelled_schedules"] == 1
    assert user.get(f"/schedules/{s['id']}").json()["state"] == "cancelled"
    assert user.get("/channels").json()["items"] == []
    with ctx.factory() as db:
        conn = db.scalar(select(YouTubeConnection))
        assert conn.refresh_token_enc is None and conn.access_token_enc is None and conn.status == "disconnected"


def test_live_mode_without_google_config_is_unavailable(ctx, user):
    ctx.settings.mode = "live"  # simulate a misconfigured live server reaching the endpoint
    ctx.settings.google_client_id = ""
    r = user.post("/channels/youtube/connect")
    assert r.status_code == 503 and r.json()["code"] == "integration_unavailable"
    ctx.settings.mode = "demo"


def test_oauth_states_are_pruned(user, ctx, clock):
    from publishing_studio.worker.engine import Worker

    _start(user)
    clock.advance(days=2)
    Worker(ctx, "m").maintenance()
    with ctx.engine.connect() as conn:
        assert conn.execute(text("select count(*) from oauth_states")).scalar() == 0
    assert timedelta(days=2)
