"""FastAPI dependencies: context, DB session, authenticated user, CSRF/origin protection, rate limits."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .context import AppContext
from .errors import Forbidden, TooMany, Unauthenticated
from .models import User, UserSession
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
    """In-process sliding window. Adequate for one API instance; documented in LIMITATIONS.md."""

    def __init__(self):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: float) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window_seconds:
                q.popleft()
            if len(q) >= limit:
                retry = int(window_seconds - (now - q[0])) + 1
                raise TooMany("Too many attempts. Please wait and try again.",
                              headers={"Retry-After": str(retry)})
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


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
