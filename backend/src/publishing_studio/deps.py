"""FastAPI dependencies: context, DB session, authenticated user, CSRF/origin protection, rate limits."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from .context import AppContext
from .db import session_scope
from .errors import Forbidden, TooMany, Unauthenticated
from .models import RateLimitHit, User, UserSession
from .security import constant_eq, hmac_hex, new_token, sha256_hex

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "X-CSRF-Token"


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def get_db(ctx: AppContext = Depends(get_ctx)) -> Iterator[Session]:
    db = ctx.factory()
    try:
        yield db
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


@dataclass
class Principal:
    user: User
    session: UserSession

    @property
    def id(self):
        return self.user.id


def _session_cookie(request: Request, ctx: AppContext) -> str | None:
    raw = request.cookies.get(ctx.settings.session_cookie_name)
    return raw if raw and 20 <= len(raw) <= 200 else None


def load_principal(request: Request, db: Session, ctx: AppContext) -> Principal | None:
    raw = _session_cookie(request, ctx)
    if not raw:
        return None
    now = ctx.clock.now()
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == sha256_hex(raw))
    ).first()
    if not row:
        return None
    sess, user = row
    if sess.revoked_at or sess.expires_at <= now or user.disabled_at:
        return None
    if now - sess.last_seen_at > timedelta(minutes=5):
        sess.last_seen_at = now
        db.commit()
    return Principal(user, sess)


def current_user(request: Request, db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)) -> Principal:
    principal = load_principal(request, db, ctx)
    if principal is None:
        raise Unauthenticated("Please sign in to continue.")
    return principal


# ------------------------------------------------------------------------------------------ CSRF
def csrf_for_session(ctx: AppContext, raw_session: str) -> str:
    return hmac_hex(ctx.settings.session_secret, "csrf:" + raw_session)


def new_anon_csrf(ctx: AppContext) -> str:
    nonce = new_token(18)
    return f"{nonce}.{hmac_hex(ctx.settings.session_secret, 'anon:' + nonce)[:32]}"


def _anon_valid(ctx: AppContext, value: str) -> bool:
    try:
        nonce, sig = value.rsplit(".", 1)
    except ValueError:
        return False
    return constant_eq(sig, hmac_hex(ctx.settings.session_secret, "anon:" + nonce)[:32])


def check_origin(request: Request, ctx: AppContext) -> None:
    origin = request.headers.get("origin")
    if origin is not None:
        if origin.rstrip("/") not in ctx.settings.allowed_origins:
            raise Forbidden("Cross-site request refused.", code="origin_refused")
        return
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise Forbidden("Cross-site request refused.", code="origin_refused")


def check_csrf(request: Request, ctx: AppContext) -> None:
    """Origin check plus a CSRF token: session-bound HMAC when signed in, signed double-submit before."""
    check_origin(request, ctx)
    supplied = request.headers.get(CSRF_HEADER, "")
    raw = _session_cookie(request, ctx)
    if raw:
        expected = csrf_for_session(ctx, raw)
        if supplied and constant_eq(supplied, expected):
            return
        # A stale/invalid session cookie must not block sign-in: fall through to double-submit.
    cookie = request.cookies.get(ctx.settings.csrf_cookie_name, "")
    if cookie and supplied and constant_eq(supplied, cookie) and _anon_valid(ctx, cookie):
        return
    raise Forbidden("Security token missing or expired. Refresh the page and try again.", code="csrf_failed")


# ----------------------------------------------------------------------------------- rate limits
class RateLimiter:
    """Sliding-window limits shared by every API instance: one row per counted attempt in ``rate_limit_hits``,
    serialised per key with a transaction-scoped advisory lock. Keys are stored as SHA-256 hashes."""

    def __init__(self, ctx: AppContext):
        self.ctx = ctx

    def hit(self, key: str, limit: int, window_seconds: float) -> None:
        now = self.ctx.clock.now()
        key_hash = sha256_hex(key)
        with session_scope(self.ctx.factory) as db:
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:h, 0))"), {"h": key_hash})
            db.execute(delete(RateLimitHit).where(RateLimitHit.key_hash == key_hash,
                                                  RateLimitHit.at <= now - timedelta(seconds=window_seconds)))
            count, oldest = db.execute(select(func.count(), func.min(RateLimitHit.at))
                                       .where(RateLimitHit.key_hash == key_hash)).one()
            if count >= limit:
                retry = int(window_seconds - (now - oldest).total_seconds()) + 1
                raise TooMany("Too many attempts. Please wait and try again.",
                              headers={"Retry-After": str(max(retry, 1))})
            db.add(RateLimitHit(key_hash=key_hash, at=now))



def client_ip(request: Request) -> str:
    """Client address for rate limits. P4_CLIENT_IP_HEADER is set only behind a platform proxy that overwrites
    that header with the real client IP (Vercel: x-real-ip); otherwise the socket peer is used."""
    ctx = getattr(request.app.state, "ctx", None)
    name = ctx.settings.client_ip_header if ctx is not None else ""
    if name:
        value = request.headers.get(name, "").split(",")[0].strip()
        if value:
            return value
    return request.client.host if request.client else "unknown"
