"""Test harness: a disposable PostgreSQL database (real concurrency semantics, not SQLite), migrated with
Alembic, an injected FakeClock, local demo storage in a temp dir and the simulated YouTube provider."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import text

from publishing_studio.clock import FakeClock
from publishing_studio.config import Settings, validate_settings
from publishing_studio.context import build_context
from publishing_studio.db import make_engine
from publishing_studio.main import create_app

from .helpers import Api

ADMIN_URL = os.environ.get("P4_TEST_ADMIN_URL", "postgresql://publisher:local-dev-only@127.0.0.1:5434/publishing")
TEST_DB = os.environ.get("P4_TEST_DB", "publishing_test")
BACKEND = Path(__file__).resolve().parents[1]
START = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def _db_url(name: str) -> str:
    base, _, _ = ADMIN_URL.rpartition("/")
    return f"{base}/{name}"


@pytest.fixture(scope="session")
def database_url() -> str:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{TEST_DB}"')
    url = _db_url(TEST_DB)
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.attributes["url"] = url.replace("postgresql://", "postgresql+psycopg://")
    command.upgrade(cfg, "head")
    return url


@pytest.fixture(scope="session")
def engine(database_url):
    eng = make_engine(database_url.replace("postgresql://", "postgresql+psycopg://"), pool_size=10)
    yield eng
    eng.dispose()


TABLES = ["publish_attempts", "publish_jobs", "activity_events", "schedules", "upload_intents", "media_assets",
          "projects", "oauth_states", "youtube_connections", "sessions", "users", "worker_heartbeat",
          "sim_remote_videos", "sim_upload_sessions", "blob_parts", "blob_objects", "rate_limit_hits"]


@pytest.fixture(autouse=True)
def clean(engine):
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
    yield


def make_settings(tmp_path: Path, database_url: str, **over) -> Settings:
    base = dict(
        mode="demo", database_url=database_url, data_dir=str(tmp_path / "data"),
        token_encryption_keys=Fernet.generate_key().decode(), session_secret="s" * 48,
        public_origin="http://localhost:3004", api_origin="http://localhost:3004",
        worker_poll_seconds=0.2, retry_base_seconds=0, processing_poll_seconds=10, armed_poll_seconds=60,
        upload_chunk_bytes=256 * 1024, sim_processing_seconds=30, max_account_bytes=50 * 1024 * 1024,
        max_video_bytes=20 * 1024 * 1024,
    )
    base.update(over)
    return validate_settings(Settings(**base))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def settings(tmp_path, database_url) -> Settings:
    return make_settings(tmp_path, database_url)


@pytest.fixture
def ctx(settings, clock, engine):
    return build_context(settings, clock=clock, engine=engine)


@pytest.fixture
def app(ctx):
    return create_app(ctx)


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app, base_url="http://localhost:3004")


@pytest.fixture
def api(app) -> Api:
    return Api(TestClient(app, base_url="http://localhost:3004"))


@pytest.fixture
def user(api) -> Api:
    api.register(f"alice-{uuid.uuid4().hex[:6]}@example.com")
    return api


@pytest.fixture
def other(app) -> Api:
    second = Api(TestClient(app, base_url="http://localhost:3004"))
    second.register(f"bob-{uuid.uuid4().hex[:6]}@example.com")
    return second
