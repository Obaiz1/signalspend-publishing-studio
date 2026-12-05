"""OAuth state handling, encrypted token vault use, refresh with per-connection locking."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import activity
from ..context import AppContext
from ..db import session_scope
from ..errors import Conflict, NotFound
from ..models import OAuthState, YouTubeConnection
from ..security import new_token, pkce_pair, sha256_hex
from .provider import ProviderError, scopes_ok

log = logging.getLogger("publishing_studio.youtube")

STATE_TTL = timedelta(minutes=10)


class ReconnectRequired(Exception):
    def __init__(self, connection_id: uuid.UUID, code: str = "reconnect_required"):
        super().__init__(code)
        self.connection_id = connection_id
        self.code = code


def owned_connection(db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, *, lock: bool = False):
    stmt = select(YouTubeConnection).where(YouTubeConnection.id == connection_id,
                                           YouTubeConnection.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    conn = db.scalar(stmt)
    if not conn:
        raise NotFound("Channel connection")
    return conn


def begin_authorization(ctx: AppContext, db: Session, *, user_id: uuid.UUID, session_id: uuid.UUID,
                        purpose: str = "connect", connection_id: uuid.UUID | None = None) -> str:
    now = ctx.clock.now()
    state = new_token(32)
    verifier, challenge = pkce_pair()
    db.add(OAuthState(
        state_hash=sha256_hex(state), user_id=user_id, session_id=session_id,
        code_verifier_enc=ctx.vault.encrypt(verifier), purpose=purpose, connection_id=connection_id,
        created_at=now, expires_at=now + STATE_TTL,
    ))
    db.commit()
    return ctx.youtube.authorization_url(state=state, code_challenge=challenge)


@dataclass
class CallbackResult:
    ok: bool
    reason: str
    connection_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None


def complete_authorization(
    ctx: AppContext, db: Session, *, state: str | None, code: str | None, error: str | None,
    session_id: uuid.UUID | None, user_id: uuid.UUID | None,
) -> CallbackResult:
    """Validate state (exists, unexpired, unconsumed, bound to this browser session), then exchange the code
    server-side and verify the actual channel. The state is consumed whatever the outcome (single use)."""
    now = ctx.clock.now()
    if not state or len(state) > 200:
        return CallbackResult(False, "state_missing")
    row = db.scalar(select(OAuthState).where(OAuthState.state_hash == sha256_hex(state)).with_for_update())
    if row is None:
        return CallbackResult(False, "state_invalid")
    if row.consumed_at is not None:
        return CallbackResult(False, "state_replayed")
    row.consumed_at = now
    db.commit()
    if row.expires_at <= now:
        return CallbackResult(False, "state_expired")
    if session_id is None or row.session_id != session_id or row.user_id != user_id:
        return CallbackResult(False, "session_mismatch")
    if error:
        return CallbackResult(False, "consent_denied" if error == "access_denied" else "provider_error",
                              user_id=row.user_id)
    if not code or len(code) > 2048:
        return CallbackResult(False, "code_missing", user_id=row.user_id)
    try:
        tokens = ctx.youtube.exchange_code(code, ctx.vault.decrypt(row.code_verifier_enc))
    except ProviderError as exc:
        log.info("oauth exchange failed code=%s", exc.code)
        return CallbackResult(False, "exchange_failed", user_id=row.user_id)
    if not scopes_ok(tokens.scopes):
        _best_effort_revoke(ctx, tokens.access_token)
        return CallbackResult(False, "partial_scopes", user_id=row.user_id)
    try:
        channels = ctx.youtube.list_my_channels(tokens.access_token)
    except ProviderError:
        _best_effort_revoke(ctx, tokens.access_token)
        return CallbackResult(False, "channel_lookup_failed", user_id=row.user_id)
    if not channels:
        _best_effort_revoke(ctx, tokens.access_token)
        return CallbackResult(False, "no_channel", user_id=row.user_id)
    if len(channels) > 1:
        _best_effort_revoke(ctx, tokens.access_token)
        return CallbackResult(False, "ambiguous_channel", user_id=row.user_id)
    channel = channels[0]
    existing = db.scalar(select(YouTubeConnection).where(
        YouTubeConnection.user_id == row.user_id, YouTubeConnection.channel_id == channel.id).with_for_update())
    if row.purpose == "reconnect":
        target = db.get(YouTubeConnection, row.connection_id) if row.connection_id else None
        if target is None or target.user_id != row.user_id or target.channel_id != channel.id:
            # Never silently move schedules to a different channel.
            _best_effort_revoke(ctx, tokens.access_token)
            return CallbackResult(False, "wrong_channel", user_id=row.user_id)
    refresh = tokens.refresh_token
    if not refresh:
        if existing and existing.refresh_token_enc and existing.status != "disconnected":
            refresh_enc = existing.refresh_token_enc  # safe reuse for the same verified channel
        else:
            _best_effort_revoke(ctx, tokens.access_token)
            return CallbackResult(False, "no_refresh_token", user_id=row.user_id)
    else:
        refresh_enc = ctx.vault.encrypt(refresh)
    conn = existing or YouTubeConnection(user_id=row.user_id, channel_id=channel.id, created_at=now, version=0)
    conn.mode = ctx.mode
    conn.channel_title = channel.title[:200]
    conn.channel_handle = (channel.handle or "")[:120] or None
    conn.scopes = sorted(set(tokens.scopes))
    conn.refresh_token_enc = refresh_enc
    conn.access_token_enc = ctx.vault.encrypt(tokens.access_token)
    conn.access_expires_at = tokens.expires_at
    conn.key_version = ctx.vault.key_version
    conn.status = "active"
    conn.last_verified_at = now
    conn.last_error_code = None
    conn.disconnected_at = None
    conn.version = (conn.version or 0) + 1
    conn.updated_at = now
    if existing is None:
        db.add(conn)
    db.flush()
    activity.record(db, user_id=row.user_id, resource_type="channel", resource_id=conn.id,
                    event_type="channel.reconnected" if row.purpose == "reconnect" or existing else "channel.connected",
                    at=now, channel=conn.channel_title, mode=ctx.mode)
    db.commit()
    return CallbackResult(True, "connected", conn.id, row.user_id)


def _best_effort_revoke(ctx: AppContext, token: str) -> None:
    try:
        ctx.youtube.revoke(token)
    except ProviderError:
        log.info("token revoke failed (ignored)")


def access_token(ctx: AppContext, connection_id: uuid.UUID) -> str:
    """Return a valid access token, refreshing under a row lock so concurrent workers never race a refresh.
    On ``invalid_grant`` the connection is marked reconnect_required and ReconnectRequired is raised."""
    with session_scope(ctx.factory) as db:
        conn = db.get(YouTubeConnection, connection_id, with_for_update=True)
        if conn is None or conn.status == "disconnected":
            raise ReconnectRequired(connection_id, "disconnected")
        if conn.status != "active":
            raise ReconnectRequired(connection_id)
        now = ctx.clock.now()
        if conn.access_token_enc and conn.access_expires_at and conn.access_expires_at > now + timedelta(seconds=90):
            return ctx.vault.decrypt(conn.access_token_enc)
        if not conn.refresh_token_enc:
            conn.status = "reconnect_required"
            conn.last_error_code = "no_refresh_token"
            db.commit()
            raise ReconnectRequired(connection_id, "no_refresh_token")
        try:
            tokens = ctx.youtube.refresh(ctx.vault.decrypt(conn.refresh_token_enc))
        except ProviderError as exc:
            if exc.kind == "auth":
                conn.status = "reconnect_required"
                conn.last_error_code = exc.code
                conn.updated_at = now
                activity.record(db, user_id=conn.user_id, resource_type="channel", resource_id=conn.id,
                                event_type="channel.reconnect_required", at=now, reason=exc.code)
                db.commit()
                raise ReconnectRequired(connection_id, exc.code) from None
            raise
        conn.access_token_enc = ctx.vault.encrypt(tokens.access_token)
        conn.access_expires_at = tokens.expires_at
        if tokens.refresh_token:  # rotation: keep the new one; otherwise preserve the stored token
            conn.refresh_token_enc = ctx.vault.encrypt(tokens.refresh_token)
        conn.key_version = ctx.vault.key_version
        conn.updated_at = now
        return tokens.access_token


def erase_tokens(ctx: AppContext, conn: YouTubeConnection, *, revoke: bool = True) -> bool:
    revoked = False
    if revoke:
        for enc in (conn.refresh_token_enc, conn.access_token_enc):
            if enc:
                try:
                    ctx.youtube.revoke(ctx.vault.decrypt(enc))
                    revoked = True
                    break
                except (ProviderError, ValueError):
                    continue
    conn.refresh_token_enc = None
    conn.access_token_enc = None
    conn.access_expires_at = None
    return revoked


def ensure_active(conn: YouTubeConnection) -> None:
    if conn.status != "active":
        raise Conflict("This channel needs to be reconnected before scheduling.", code="channel_not_active")
