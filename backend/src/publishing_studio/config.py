"""Typed startup configuration.

Demo mode selects only simulated providers and a local private file store. Live mode fails closed
when any secret or origin it depends on is missing or unsafe.
"""

from __future__ import annotations

import json
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from cryptography.fernet import Fernet
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT4_ROOT = BACKEND_ROOT.parent

DEMO_DB_PASSWORD = "local-dev-only"


class ConfigError(RuntimeError):
    """Raised when the configuration is unsafe for the selected mode."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="P4_", env_file=None, extra="ignore")

    mode: Literal["demo", "live"] = "demo"
    public_origin: str = "http://localhost:3004"
    api_origin: str = "http://localhost:8004"
    database_url: str = f"postgresql://publisher:{DEMO_DB_PASSWORD}@127.0.0.1:5434/publishing"

    # Comma-separated Fernet keys. The first key encrypts; all keys decrypt (rotation).
    token_encryption_keys: str = ""
    # HMAC secret for CSRF tokens and local signed blob URLs.
    session_secret: str = ""
    session_cookie_name: str = "p4_session"
    csrf_cookie_name: str = "p4_csrf"
    session_ttl_hours: int = Field(default=168, ge=1, le=720)

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:3004/api/publishing/v1/channels/youtube/callback"

    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket: str = ""
    r2_region: str = "auto"
    # Optional override (tests against an S3-compatible endpoint). Defaults to the R2 account endpoint.
    r2_endpoint: str = ""

    data_dir: str = str(PROJECT4_ROOT / ".data")

    max_video_bytes: int = Field(default=209_715_200, gt=0)
    max_image_bytes: int = Field(default=10_485_760, gt=0)
    max_thumbnail_bytes: int = Field(default=2_097_152, gt=0)
    max_images_per_project: int = Field(default=10, gt=0)
    max_account_bytes: int = Field(default=524_288_000, gt=0)
    max_total_bytes: int = Field(default=8 * 1024**3, gt=0)
    upload_intent_minutes: int = Field(default=20, ge=1, le=120)
    signed_url_seconds: int = Field(default=600, ge=30, le=3600)

    worker_poll_seconds: float = Field(default=15, ge=0.2, le=300)
    worker_lease_seconds: int = Field(default=300, ge=10, le=3600)
    public_stage_lead_minutes: int = Field(default=30, ge=5, le=24 * 60)
    late_grace_minutes: int = Field(default=60, ge=1, le=24 * 60)
    upload_chunk_bytes: int = Field(default=8 * 1024 * 1024, gt=0)
    max_stage_attempts: int = Field(default=6, ge=1, le=20)
    heartbeat_stale_seconds: int = Field(default=120, ge=10)
    retry_base_seconds: float = Field(default=30, ge=0, le=600)
    processing_poll_seconds: float = Field(default=30, ge=0, le=600)
    armed_poll_seconds: float = Field(default=120, ge=0, le=3600)
    processing_timeout_minutes: int = Field(default=180, ge=1)
    sim_processing_seconds: float = Field(default=20, ge=0, le=600)

    allow_real_uploads: bool = False
    # Registrations per client IP per hour (raise only for local end-to-end test runs).
    register_per_hour: int = Field(default=8, ge=1, le=1000)
    default_timezone: str = "Asia/Karachi"
    # Demo-only: lets the composer inject a simulated provider fault to demonstrate retries/failures.
    demo_fault_injection: bool = True

    # ---- Serverless hosting (e.g. Vercel): no shared disk and no always-on worker process.
    # "auto" = local disk in demo mode, Cloudflare R2 in live mode. "database" = demo media kept in PostgreSQL.
    storage_backend: Literal["auto", "database"] = "auto"
    # Verify an uploaded video inside its "complete" request instead of in the worker (small files only).
    inline_video_verify: bool = False
    # Enables {prefix}/internal/worker-tick, called by a scheduler with "Authorization: Bearer <secret>".
    worker_tick_secret: str = ""
    # How long one tick may keep working (keep it below the platform's function time limit).
    worker_tick_budget_seconds: float = Field(default=240, ge=1, le=900)
    # For the UI: 0 = an always-on worker; N = the worker runs about every N minutes.
    worker_period_minutes: int = Field(default=0, ge=0, le=24 * 60)
    # Header carrying the real client IP, set only behind a proxy that overwrites it (Vercel: x-real-ip).
    client_ip_header: str = ""

    @field_validator("public_origin", "api_origin")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    # ------------------------------------------------------------------ derived values
    @property
    def is_demo(self) -> bool:
        return self.mode == "demo"

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def cookie_secure(self) -> bool:
        return self.public_origin.startswith("https://")

    @property
    def allowed_origins(self) -> set[str]:
        return {self.public_origin}

    @property
    def storage_dir(self) -> Path:
        return Path(self.data_dir) / "storage"

    @property
    def fernet_keys(self) -> list[str]:
        return [k.strip() for k in self.token_encryption_keys.split(",") if k.strip()]

    @property
    def r2_endpoint_url(self) -> str:
        if self.r2_endpoint:
            return self.r2_endpoint.rstrip("/")
        return f"https://{self.r2_account_id}.r2.cloudflarestorage.com"

    @property
    def r2_configured(self) -> bool:
        return all([self.r2_account_id or self.r2_endpoint, self.r2_access_key_id,
                    self.r2_secret_access_key, self.r2_bucket])

    @property
    def google_configured(self) -> bool:
        return all([self.google_client_id, self.google_client_secret, self.google_redirect_uri])


def _is_loopback(origin: str) -> bool:
    host = urlparse(origin).hostname or ""
    return host in {"localhost", "127.0.0.1", "::1"}


def _read_keys(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text("utf8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get("fernet") and data.get("session") else {}


def _demo_keys(settings: Settings) -> None:
    """Demo mode needs no secrets from the user: generate local ones once and share them via the
    private data directory so the API and worker agree. Never used in live mode."""
    if settings.fernet_keys and settings.session_secret:
        return
    path = Path(settings.data_dir) / "demo-keys.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _read_keys(path)
    if not data:
        # First writer wins: link a fully written temp file into place (atomic, fails if it already exists),
        # so an API and a worker starting together on an empty volume can never end up with different keys.
        fresh = {"fernet": Fernet.generate_key().decode(), "session": secrets.token_urlsafe(48)}
        tmp = path.with_name(f".demo-keys.{secrets.token_hex(6)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf8") as fh:
            json.dump(fresh, fh)
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass
        except OSError:  # filesystem without hard links: fall back to a plain atomic replace
            if not path.exists():
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        data = _read_keys(path)
        if not data:
            raise RuntimeError(f"could not read demo keys from {path}")
    if not settings.fernet_keys:
        settings.token_encryption_keys = data["fernet"]
    if not settings.session_secret:
        settings.session_secret = data["session"]


def validate_settings(settings: Settings) -> Settings:
    """Fail closed. Returns the (possibly completed) settings."""
    problems: list[str] = []
    for key in settings.fernet_keys:
        try:
            Fernet(key.encode())
        except (ValueError, TypeError):
            problems.append("P4_TOKEN_ENCRYPTION_KEYS contains an invalid Fernet key")
            break
    if settings.worker_tick_secret and len(settings.worker_tick_secret) < 32:
        problems.append("P4_WORKER_TICK_SECRET must be at least 32 characters")
    if settings.storage_backend == "database" and not settings.is_demo:
        problems.append("P4_STORAGE_BACKEND=database is for demo mode only (live mode stores media in R2)")
    if settings.is_demo:
        if settings.allow_real_uploads:
            problems.append("P4_ALLOW_REAL_UPLOADS must be false in demo mode")
        _demo_keys(settings)
    else:
        if not settings.fernet_keys:
            problems.append("P4_TOKEN_ENCRYPTION_KEYS is required in live mode")
        if len(settings.session_secret) < 32:
            problems.append("P4_SESSION_SECRET (>= 32 characters) is required in live mode")
        if DEMO_DB_PASSWORD in settings.database_url:
            problems.append("P4_DATABASE_URL must not use the demo password in live mode")
        if not settings.google_configured:
            problems.append("Google OAuth client settings are required in live mode")
        if not settings.r2_configured:
            problems.append("Cloudflare R2 settings are required in live mode")
        for name in ("public_origin", "google_redirect_uri"):
            value = getattr(settings, name)
            if not value.startswith("https://") and not _is_loopback(value):
                problems.append(f"P4_{name.upper()} must use https outside loopback")
        if settings.google_redirect_uri and not settings.google_redirect_uri.startswith(
            settings.public_origin + "/"
        ):
            problems.append("P4_GOOGLE_REDIRECT_URI must be on P4_PUBLIC_ORIGIN (same-origin callback)")
    if problems:
        raise ConfigError("; ".join(problems))
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return validate_settings(Settings())
