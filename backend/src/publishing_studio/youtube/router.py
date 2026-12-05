"""Channel connections: Google OAuth connect/callback/reconnect, verification and safe disconnect."""

from __future__ import annotations

import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import activity
from ..context import AppContext
from ..deps import Principal, check_csrf, current_user, get_ctx, get_db, load_principal
from ..errors import Conflict, NotFound, Unavailable
from ..models import PublishJob, Schedule, YouTubeConnection
from ..schedules import service as schedules
from ..schedules import state as S
from . import service
from .provider import REQUIRED_SCOPES, ProviderError

router = APIRouter(prefix="/channels", tags=["channels"])

SCOPE_EXPLANATION = {
    "https://www.googleapis.com/auth/youtube.force-ssl": (
        "See, edit and upload videos on your YouTube channel. Used only to: read your channel identity, upload "
        "the videos you schedule (always private first), set their thumbnail, title, description and "
        "visibility, schedule their release, and read their status back. No comments, analytics or other "
        "channels are accessed."
    ),
}


class DisconnectIn(BaseModel):
    acknowledge_armed: bool = False


def _out(conn: YouTubeConnection, counts: dict[str, int] | None = None) -> dict:
    return {
        "id": conn.id, "mode": conn.mode, "channel_id": conn.channel_id, "channel_title": conn.channel_title,
        "channel_handle": conn.channel_handle, "scopes": conn.scopes, "status": conn.status,
        "last_verified_at": conn.last_verified_at, "last_error_code": conn.last_error_code,
        "created_at": conn.created_at, "updated_at": conn.updated_at, "simulated": conn.mode == "demo",
        "active_schedules": (counts or {}).get(str(conn.id), 0),
    }


def _available(ctx: AppContext) -> None:
    if not ctx.settings.is_demo and not ctx.settings.google_configured:
        raise Unavailable("Google OAuth is not configured on this server.")


@router.get("")
def list_channels(principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                  ctx: AppContext = Depends(get_ctx)):
    conns = db.scalars(select(YouTubeConnection).where(
        YouTubeConnection.user_id == principal.id, YouTubeConnection.status != "disconnected")
        .order_by(YouTubeConnection.created_at)).all()
    counts: dict[str, int] = {}
    for s in db.scalars(select(Schedule).where(Schedule.user_id == principal.id, Schedule.deleted_at.is_(None),
                                               Schedule.state.notin_([S.COMPLETED, S.CANCELLED, S.FAILED]))):
        counts[str(s.connection_id)] = counts.get(str(s.connection_id), 0) + 1
    return {
        "items": [_out(c, counts) for c in conns],
        "mode": ctx.mode,
        "oauth_configured": ctx.settings.is_demo or ctx.settings.google_configured,
        "scopes": [{"scope": s, "explanation": SCOPE_EXPLANATION.get(s, "")} for s in REQUIRED_SCOPES],
        "notes": [
            "Google OAuth apps in 'Testing' issue refresh tokens that expire after about 7 days; reconnect when "
            "prompted.",
            "Connecting does not publish anything. Each schedule needs your separate approval.",
        ] if not ctx.settings.is_demo else [
            "SIMULATED — demo mode uses a local consent screen and a simulated channel. Nothing reaches Google.",
        ],
    }


@router.post("/youtube/connect")
def connect(request: Request, principal: Principal = Depends(current_user), db: Session = Depends(get_db),
            ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    _available(ctx)
    url = service.begin_authorization(ctx, db, user_id=principal.id, session_id=principal.session.id)
    return {"authorization_url": url}


@router.post("/{connection_id}/reconnect")
def reconnect(connection_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
              db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    _available(ctx)
    conn = service.owned_connection(db, principal.id, connection_id)
    if conn.status == "disconnected":
        raise Conflict("This connection was removed. Connect the channel again instead.", code="disconnected")
    url = service.begin_authorization(ctx, db, user_id=principal.id, session_id=principal.session.id,
                                      purpose="reconnect", connection_id=conn.id)
    return {"authorization_url": url}


@router.get("/youtube/callback", include_in_schema=False)
def callback(request: Request, state: str | None = Query(default=None, max_length=200),
             code: str | None = Query(default=None, max_length=2048),
             error: str | None = Query(default=None, max_length=100),
             db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    principal = load_principal(request, db, ctx)
    result = service.complete_authorization(
        ctx, db, state=state, code=code, error=error,
        session_id=principal.session.id if principal else None, user_id=principal.id if principal else None,
    )
    resumed = 0
    if result.ok and result.connection_id:
        resumed = schedules.resume_after_reconnect(ctx, db, result.connection_id)
        db.commit()
    params = {"result": "connected" if result.ok else "error", "reason": result.reason}
    if resumed:
        params["resumed"] = str(resumed)
    response = RedirectResponse(f"{ctx.settings.public_origin}/channels?{urlencode(params)}", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.post("/{connection_id}/verify")
def verify(connection_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
           db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    """Check the stored authorization still works and still points at the same channel."""
    check_csrf(request, ctx)
    conn = service.owned_connection(db, principal.id, connection_id)
    channel_id = conn.channel_id
    db.commit()
    try:
        token = service.access_token(ctx, connection_id)
        channels = ctx.youtube.list_my_channels(token)
    except service.ReconnectRequired as exc:
        conn = service.owned_connection(db, principal.id, connection_id)
        return {"ok": False, "status": conn.status, "reason": exc.code}
    except ProviderError as exc:
        return {"ok": False, "status": "unknown", "reason": exc.code}
    conn = service.owned_connection(db, principal.id, connection_id, lock=True)
    if [c.id for c in channels] != [channel_id]:
        conn.status = "reconnect_required"
        conn.last_error_code = "channel_changed"
        db.commit()
        return {"ok": False, "status": conn.status, "reason": "channel_changed"}
    conn.last_verified_at = ctx.clock.now()
    conn.last_error_code = None
    db.commit()
    return {"ok": True, "status": conn.status, "last_verified_at": conn.last_verified_at}


@router.get("/{connection_id}/impact")
def impact(connection_id: uuid.UUID, principal: Principal = Depends(current_user), db: Session = Depends(get_db)):
    service.owned_connection(db, principal.id, connection_id)
    return schedules.disconnect_impact(db, principal.id, connection_id)


@router.delete("/{connection_id}")
def disconnect(connection_id: uuid.UUID, body: DisconnectIn, request: Request,
               principal: Principal = Depends(current_user), db: Session = Depends(get_db),
               ctx: AppContext = Depends(get_ctx)):
    """Disconnect safely: refuse while uploads are in flight; armed native releases must be cancelled first
    or explicitly acknowledged (they will still go public on YouTube). Local-only schedules are cancelled."""
    check_csrf(request, ctx)
    conn = service.owned_connection(db, principal.id, connection_id, lock=True)
    if conn.status == "disconnected":
        raise NotFound("Channel connection")
    impact_data = schedules.disconnect_impact(db, principal.id, connection_id)
    if impact_data["in_flight"]:
        raise Conflict("Uploads to this channel are in progress. Wait for them to finish or cancel them first.",
                       code="uploads_in_flight")
    if impact_data["armed"] and not body.acknowledge_armed:
        raise Conflict("Some videos are already scheduled for public release on YouTube. Cancel them first, or "
                       "acknowledge that they will still be published and must be managed in YouTube Studio.",
                       code="armed_releases")
    now = ctx.clock.now()
    cancelled = 0
    for item in impact_data["local_only"] + impact_data["remote_private"] + impact_data["armed"]:
        job = db.scalar(select(PublishJob).where(PublishJob.schedule_id == uuid.UUID(item["id"]),
                                                 PublishJob.job_type == "publish").with_for_update())
        sched = db.get(Schedule, uuid.UUID(item["id"]), with_for_update=True)
        note = "Channel disconnected."
        if item in impact_data["armed"]:
            note = "Channel disconnected while a native release was scheduled on YouTube; it was NOT cancelled " \
                   "remotely. Manage it in YouTube Studio."
        elif sched.provider_video_id:
            note = "Channel disconnected; the private video remains on YouTube."
        if sched.state == S.ARMED:
            S.transition(sched, S.CANCEL_REQUESTED)  # local record only; the remote schedule is untouched
        schedules._finish_cancel(ctx, db, sched, job, note=note)
        sched.version += 1
        cancelled += 1
    revoked = service.erase_tokens(ctx, conn, revoke=True)
    conn.status = "disconnected"
    conn.disconnected_at = now
    conn.version += 1
    activity.record(db, user_id=principal.id, resource_type="channel", resource_id=conn.id,
                    event_type="channel.disconnected", at=now, cancelled_schedules=cancelled,
                    google_revoked=revoked, armed_left_remote=len(impact_data["armed"]))
    db.commit()
    return {"status": "disconnected", "cancelled_schedules": cancelled, "google_access_revoked": revoked,
            "armed_left_on_youtube": len(impact_data["armed"])}


@router.post("/{connection_id}/simulate-revoke", include_in_schema=False)
def simulate_revoke(connection_id: uuid.UUID, request: Request, principal: Principal = Depends(current_user),
                    db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    """Demo only: make the next token refresh fail with invalid_grant to show the reconnect flow."""
    check_csrf(request, ctx)
    if not ctx.settings.is_demo:
        raise NotFound()
    conn = service.owned_connection(db, principal.id, connection_id, lock=True)
    conn.refresh_token_enc = ctx.vault.encrypt("sim-revoked")
    conn.access_expires_at = ctx.clock.now()
    db.commit()
    return {"ok": True}
