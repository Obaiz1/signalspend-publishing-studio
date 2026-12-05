"""Accounts, sessions, CSRF/origin protection, rate limits and tenant isolation."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from publishing_studio.models import User, UserSession

from .helpers import PASSWORD, Api, P


def test_register_login_logout_and_me(api, ctx):
    api.register("Alice@Example.com", name="  Alice   A ")
    me = api.get("/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == "Alice@example.com"  # domain normalised by the validator
    assert body["user"]["display_name"] == "Alice A"
    assert body["mode"] == "demo"
    assert api.post("/auth/logout").status_code == 204
    assert api.get("/auth/me").status_code == 401
    # Email is normalised: a different casing logs in to the same account.
    assert api.login("alice@example.COM").status_code == 200
    assert api.get("/auth/me").status_code == 200


def test_password_is_argon2id_and_never_returned(api, ctx):
    r = api.register("hash@example.com")
    assert PASSWORD not in r.text and "password" not in r.json()["user"]
    with ctx.factory() as db:
        user = db.scalar(select(User).where(User.normalized_email == "hash@example.com"))
        assert user.password_hash.startswith("$argon2id$")
        token_hashes = db.scalars(select(UserSession.token_hash)).all()
    cookie = api.c.cookies.get(ctx.settings.session_cookie_name)
    assert cookie and cookie not in token_hashes  # only the SHA-256 of the token is stored
    assert all(len(h) == 64 for h in token_hashes)


def test_session_cookie_flags(api, ctx):
    r = api.register("flags@example.com")
    cookie = [h for h in r.headers.get_list("set-cookie") if h.startswith(ctx.settings.session_cookie_name)][0]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
    assert "Secure" not in cookie  # loopback http origin; https origins get Secure


def test_duplicate_email_and_validation(api, app):
    api.register("dup@example.com")
    other = Api(TestClient(app, base_url="http://localhost:3004"))
    other.refresh_csrf()
    r = other.post("/auth/register", {"email": "DUP@example.com", "password": PASSWORD, "display_name": "x"})
    assert r.status_code == 409 and r.json()["code"] == "email_taken"
    r = other.post("/auth/register", {"email": "not-an-email", "password": "short", "display_name": ""})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "validation_failed" and {"email", "password", "display_name"} <= set(body["field_errors"])
    assert "request_id" in body
    r = other.post("/auth/register", {"email": "tz@example.com", "password": PASSWORD, "display_name": "x",
                                      "timezone": "Mars/Olympus"})
    assert r.status_code == 422 and "timezone" in r.json()["field_errors"]


def test_wrong_password_is_generic(api, app):
    api.register("gen@example.com")
    a = Api(TestClient(app, base_url="http://localhost:3004"))
    wrong = a.login("gen@example.com", "not the password!!")
    missing = a.login("nobody@example.com", "not the password!!")
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json()["message"] == missing.json()["message"] == "Email or password is incorrect."


def test_csrf_required_and_origin_checked(api, app):
    api.register("csrf@example.com")
    r = api.c.post(f"{P}/projects", json={"name": "No token"})
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    r = api.c.post(f"{P}/projects", json={"name": "Bad token"}, headers={"X-CSRF-Token": "nope"})
    assert r.status_code == 403
    r = api.c.post(f"{P}/projects", json={"name": "Evil"},
                   headers={"X-CSRF-Token": api.csrf, "Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "origin_refused"
    r = api.c.post(f"{P}/projects", json={"name": "Cross"},
                   headers={"X-CSRF-Token": api.csrf, "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    ok = api.c.post(f"{P}/projects", json={"name": "Good"},
                    headers={"X-CSRF-Token": api.csrf, "Origin": "http://localhost:3004"})
    assert ok.status_code == 201
    # Anonymous double-submit token must be server-signed: a forged cookie/header pair is refused.
    anon = TestClient(app, base_url="http://localhost:3004")
    anon.cookies.set("p4_csrf", "forged.value")
    r = anon.post(f"{P}/auth/login", json={"email": "csrf@example.com", "password": PASSWORD},
                  headers={"X-CSRF-Token": "forged.value"})
    assert r.status_code == 403


def test_session_expiry_and_rotation(api, ctx, clock):
    api.register("exp@example.com")
    old_cookie = api.c.cookies.get(ctx.settings.session_cookie_name)
    assert api.login("exp@example.com").status_code == 200
    new_cookie = api.c.cookies.get(ctx.settings.session_cookie_name)
    assert new_cookie != old_cookie  # rotated at login
    stale = TestClient(api.c.app, base_url="http://localhost:3004")
    stale.cookies.set(ctx.settings.session_cookie_name, old_cookie)
    assert stale.get(f"{P}/auth/me").status_code == 401  # previous session revoked
    clock.advance(hours=ctx.settings.session_ttl_hours + 1)
    assert api.get("/auth/me").status_code == 401


def test_login_rate_limit(api, app):
    api.register("rate@example.com")
    a = Api(TestClient(app, base_url="http://localhost:3004"))
    codes = [a.login("rate@example.com", "wrong password here").status_code for _ in range(9)]
    assert codes[:8] == [401] * 8 and codes[8] == 429


def test_disabled_account_cannot_sign_in(api, ctx):
    api.register("dis@example.com")
    with ctx.factory() as db:
        user = db.scalar(select(User).where(User.normalized_email == "dis@example.com"))
        user.disabled_at = ctx.clock.now()
        db.commit()
    assert api.get("/auth/me").status_code == 401
    assert api.login("dis@example.com").status_code == 401


def test_profile_and_password_change(user, app):
    r = user.patch("/auth/profile", {"display_name": "New Name", "timezone": "Europe/London"})
    assert r.status_code == 200 and r.json()["timezone"] == "Europe/London"
    second = Api(TestClient(app, base_url="http://localhost:3004"))
    assert second.login(user.user["email"]).status_code == 200
    r = user.post("/auth/password", {"current_password": "wrong one!!", "new_password": "another long secret"})
    assert r.status_code == 422
    r = user.post("/auth/password", {"current_password": PASSWORD, "new_password": "another long secret"})
    assert r.status_code == 204
    assert second.get("/auth/me").status_code == 401  # other sessions signed out
    assert user.get("/auth/me").status_code == 200


def test_two_user_isolation(user, other):
    project = user.project("Alice's secret product")
    pid = project["id"]
    assert other.get(f"/projects/{pid}").status_code == 404
    assert other.patch(f"/projects/{pid}", {"name": "pwned", "version": 1}).status_code == 404
    assert other.delete(f"/projects/{pid}").status_code == 404
    assert other.get(f"/projects/{pid}/brief").status_code == 404
    assert other.get("/projects").json()["items"] == []
    r = other.post("/media/uploads/init", {"project_id": pid, "kind": "image", "filename": "x.png",
                                           "mime": "image/png", "size": 100, "angle": "front"})
    assert r.status_code == 404
    assert user.get(f"/projects/{pid}").status_code == 200


def test_unauthenticated_requests(client):
    for path in ("/auth/me", "/projects", "/media", "/channels", "/schedules", "/dashboard"):
        r = client.get(P + path)
        assert r.status_code == 401, path
        assert r.json()["code"] == "unauthenticated"


def test_account_deletion_requires_reauth_and_disables(user, ctx):
    r = user.delete("/auth/account", {"password": "wrong!!!!!!", "confirm": "DELETE MY ACCOUNT"})
    assert r.status_code == 422
    r = user.delete("/auth/account", {"password": PASSWORD, "confirm": "nope"})
    assert r.status_code == 422
    r = user.delete("/auth/account", {"password": PASSWORD, "confirm": "DELETE MY ACCOUNT"})
    assert r.status_code == 202 and "YouTube" in r.json()["message"]
    assert user.get("/auth/me").status_code == 401
    assert user.login(user.user["email"]).status_code == 401
    with ctx.factory() as db:
        assert db.scalar(select(User).where(User.normalized_email == user.user["email"].lower())).disabled_at


def test_session_last_seen_updates_are_throttled(user, ctx, clock):
    with ctx.factory() as db:
        before = db.scalar(select(UserSession.last_seen_at))
    clock.advance(minutes=6)
    user.get("/auth/me")
    with ctx.factory() as db:
        after = db.scalar(select(UserSession.last_seen_at))
    assert after - before >= timedelta(minutes=6)
