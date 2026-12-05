"""Accounts, sessions, CSRF bootstrap, profile and account deletion."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import activity
from ..context import AppContext
from ..deps import (
    Principal,
    RateLimiter,
    check_csrf,
    client_ip,
    csrf_for_session,
    current_user,
    get_ctx,
    get_db,
    load_principal,
    new_anon_csrf,
)
from ..errors import Conflict, Invalid, Unauthenticated
from ..models import PublishJob, User, UserSession
from ..security import hash_password, needs_rehash, new_token, sha256_hex, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

COMMON_PASSWORDS = {"password123", "1234567890", "qwertyuiop", "password1234", "letmein1234", "iloveyou12"}


@lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    return frozenset(available_timezones())


def valid_timezone(value: str) -> str:
    if value not in _zones():
        raise ValueError("Choose a valid IANA time zone, e.g. Asia/Karachi")
    return value


def normalize_email(email: str) -> str:
    return email.strip().lower()


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    display_name: str
    timezone: str
    created_at: datetime
    is_demo: bool


class SessionOut(BaseModel):
    user: UserOut
    csrf_token: str
    mode: str


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=80)
    timezone: str = "Asia/Karachi"

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        return valid_timezone(v)

    @field_validator("display_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Enter a display name")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        if len(set(v)) < 4:
            raise ValueError("Use a less repetitive password")
        if v.lower() in COMMON_PASSWORDS:
            raise ValueError("This password is too common")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ProfileIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        return valid_timezone(v) if v is not None else v


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


class DeleteAccountIn(BaseModel):
    password: str = Field(min_length=1, max_length=128)
    confirm: str

    @field_validator("confirm")
    @classmethod
    def _confirm(cls, v: str) -> str:
        if v != "DELETE MY ACCOUNT":
            raise ValueError('Type "DELETE MY ACCOUNT" to confirm')
        return v


def limiter(ctx: AppContext) -> RateLimiter:
    return ctx.extras.setdefault("limiter", RateLimiter(ctx))


def _set_session_cookie(response: Response, ctx: AppContext, raw: str, expires: datetime) -> None:
    response.set_cookie(
        ctx.settings.session_cookie_name, raw, httponly=True, secure=ctx.settings.cookie_secure,
        samesite="lax", path="/", max_age=int((expires - ctx.clock.now()).total_seconds()),
    )


def start_session(db: Session, ctx: AppContext, user: User, response: Response) -> str:
    now = ctx.clock.now()
    raw = new_token(32)
    expires = now + timedelta(hours=ctx.settings.session_ttl_hours)
    db.add(UserSession(token_hash=sha256_hex(raw), user_id=user.id, created_at=now, expires_at=expires,
                       last_seen_at=now))
    _set_session_cookie(response, ctx, raw, expires)
    return csrf_for_session(ctx, raw)


def _revoke_current(request: Request, db: Session, ctx: AppContext) -> None:
    raw = request.cookies.get(ctx.settings.session_cookie_name)
    if raw:
        db.execute(
            update(UserSession).where(UserSession.token_hash == sha256_hex(raw), UserSession.revoked_at.is_(None))
            .values(revoked_at=ctx.clock.now())
        )


@router.get("/csrf")
def csrf(request: Request, response: Response, db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    response.headers["Cache-Control"] = "no-store"
    principal = load_principal(request, db, ctx)
    if principal:
        return {"csrf_token": csrf_for_session(ctx, request.cookies[ctx.settings.session_cookie_name])}
    token = request.cookies.get(ctx.settings.csrf_cookie_name) or new_anon_csrf(ctx)
    response.set_cookie(ctx.settings.csrf_cookie_name, token, httponly=False, secure=ctx.settings.cookie_secure,
                        samesite="strict", path="/", max_age=86400)
    return {"csrf_token": token}


@router.post("/register", status_code=201, response_model=SessionOut)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db),
             ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    limiter(ctx).hit(f"register:{client_ip(request)}", ctx.settings.register_per_hour, 3600)
    email = normalize_email(body.email)
    if email in body.password.lower():
        raise Invalid("Some fields need attention.", field_errors={"password": "Do not include your email"})
    user = User(email=body.email.strip(), normalized_email=email, password_hash=hash_password(body.password),
                display_name=body.display_name, timezone=body.timezone)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("An account already exists for this email. Try signing in instead.",
                       code="email_taken", field_errors={"email": "Already registered"}) from None
    _revoke_current(request, db, ctx)
    token = start_session(db, ctx, user, response)
    activity.record(db, user_id=user.id, resource_type="user", resource_id=user.id, event_type="account.created",
                    at=ctx.clock.now())
    db.commit()
    return SessionOut(user=UserOut.model_validate(user), csrf_token=token, mode=ctx.mode)


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db),
          ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    email = normalize_email(body.email)
    limiter(ctx).hit(f"login-ip:{client_ip(request)}", 30, 300)
    limiter(ctx).hit(f"login:{client_ip(request)}:{email}", 8, 300)
    user = db.scalar(select(User).where(User.normalized_email == email))
    # verify_password runs a real Argon2 check even for unknown emails (timing equalisation).
    ok = verify_password(user.password_hash if user else None, body.password)
    if not user or not ok or user.disabled_at:
        raise Unauthenticated("Email or password is incorrect.", code="invalid_credentials")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    _revoke_current(request, db, ctx)  # rotate: never reuse a pre-login session
    token = start_session(db, ctx, user, response)
    activity.record(db, user_id=user.id, resource_type="user", resource_id=user.id, event_type="auth.login",
                    at=ctx.clock.now())
    db.commit()
    return SessionOut(user=UserOut.model_validate(user), csrf_token=token, mode=ctx.mode)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    _revoke_current(request, db, ctx)
    db.commit()
    response.delete_cookie(ctx.settings.session_cookie_name, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=SessionOut)
def me(request: Request, response: Response, principal: Principal = Depends(current_user),
       ctx: AppContext = Depends(get_ctx)):
    response.headers["Cache-Control"] = "no-store"
    raw = request.cookies[ctx.settings.session_cookie_name]
    return SessionOut(user=UserOut.model_validate(principal.user), csrf_token=csrf_for_session(ctx, raw),
                      mode=ctx.mode)


@router.patch("/profile", response_model=UserOut)
def profile(body: ProfileIn, request: Request, principal: Principal = Depends(current_user),
            db: Session = Depends(get_db), ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    user = db.get(User, principal.id)
    if body.display_name is not None:
        user.display_name = " ".join(body.display_name.split())
    if body.timezone is not None:
        user.timezone = body.timezone
    user.updated_at = ctx.clock.now()
    db.commit()
    return UserOut.model_validate(user)


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, request: Request, response: Response,
                    principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                    ctx: AppContext = Depends(get_ctx)):
    check_csrf(request, ctx)
    limiter(ctx).hit(f"password:{principal.id}", 5, 900)
    user = db.get(User, principal.id)
    if not verify_password(user.password_hash, body.current_password):
        raise Invalid("Some fields need attention.", field_errors={"current_password": "Incorrect password"})
    RegisterIn(email=user.email, password=body.new_password, display_name=user.display_name)  # same policy
    user.password_hash = hash_password(body.new_password)
    # Sign out every other session.
    db.execute(update(UserSession).where(UserSession.user_id == user.id, UserSession.id != principal.session.id,
                                         UserSession.revoked_at.is_(None)).values(revoked_at=ctx.clock.now()))
    activity.record(db, user_id=user.id, resource_type="user", resource_id=user.id,
                    event_type="auth.password_changed", at=ctx.clock.now())
    db.commit()
    response.status_code = 204
    return response


@router.delete("/account", status_code=202)
def delete_account(body: DeleteAccountIn, request: Request, response: Response,
                   principal: Principal = Depends(current_user), db: Session = Depends(get_db),
                   ctx: AppContext = Depends(get_ctx)):
    """Re-authenticate, disable the account, revoke sessions and hand cleanup to a durable worker job
    (disarm native schedules where possible, revoke Google tokens, purge storage, delete rows)."""
    check_csrf(request, ctx)
    limiter(ctx).hit(f"delete:{principal.id}", 5, 900)
    user = db.get(User, principal.id, with_for_update=True)
    if not verify_password(user.password_hash, body.password):
        raise Invalid("Some fields need attention.", field_errors={"password": "Incorrect password"})
    now = ctx.clock.now()
    user.disabled_at = now
    user.deletion_requested_at = now
    db.execute(update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
               .values(revoked_at=now))
    existing = db.scalar(select(func.count()).select_from(PublishJob).where(
        PublishJob.user_id == user.id, PublishJob.job_type == "account_cleanup",
        PublishJob.state.in_(["queued", "running"])))
    if not existing:
        db.add(PublishJob(user_id=user.id, job_type="account_cleanup", stage="start", state="queued", run_after=now,
                          payload={"requested_at": now.isoformat()}))
    db.commit()
    response.delete_cookie(ctx.settings.session_cookie_name, path="/")
    return {
        "status": "deletion_scheduled",
        "message": "Your account is disabled. A background job will disarm native YouTube schedules it can "
                   "still reach, revoke Google access, and delete your files and records. Videos already on "
                   "YouTube are not deleted; manage them in YouTube Studio.",
    }
