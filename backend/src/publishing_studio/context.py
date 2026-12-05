"""Dependency container shared by the API and the worker (both build one from Settings)."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from .clock import Clock, SystemClock
from .config import Settings
from .db import make_engine, make_session_factory
from .media.storage import DatabaseStorage, LocalStorage, ObjectStorage, R2Storage
from .security import TokenVault
from .youtube.google import GoogleYouTube
from .youtube.provider import YouTubeProvider
from .youtube.simulated import SimulatedYouTube


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    factory: sessionmaker[Session]
    clock: Clock
    vault: TokenVault
    storage: ObjectStorage
    youtube: YouTubeProvider
    extras: dict = field(default_factory=dict)

    @property
    def mode(self) -> str:
        return self.settings.mode


def build_context(
    settings: Settings,
    *,
    clock: Clock | None = None,
    engine: Engine | None = None,
    storage: ObjectStorage | None = None,
    youtube: YouTubeProvider | None = None,
) -> AppContext:
    clock = clock or SystemClock()
    engine = engine or make_engine(settings.sqlalchemy_url)
    factory = make_session_factory(engine)
    vault = TokenVault(settings.fernet_keys)
    if storage is None:
        if settings.is_demo and settings.storage_backend == "database":
            storage = DatabaseStorage(engine, settings.session_secret, settings.api_origin,
                                      clock=lambda: clock.now().timestamp())
        elif settings.is_demo:
            storage = LocalStorage(
                settings.storage_dir, settings.session_secret, settings.api_origin,
                clock=lambda: clock.now().timestamp(),
            )
        else:
            storage = R2Storage(
                endpoint_url=settings.r2_endpoint_url,
                access_key=settings.r2_access_key_id,
                secret_key=settings.r2_secret_access_key,
                bucket=settings.r2_bucket,
                region=settings.r2_region,
            )
    if youtube is None:
        if settings.is_demo:
            youtube = SimulatedYouTube(factory, clock, settings.public_origin,
                                       processing_seconds=settings.sim_processing_seconds)
        else:
            youtube = GoogleYouTube(
                client_id=settings.google_client_id,
                client_secret=settings.google_client_secret,
                redirect_uri=settings.google_redirect_uri,
            )
    return AppContext(settings, engine, factory, clock, vault, storage, youtube)
