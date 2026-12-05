"""Configuration fails closed: live mode refuses to start half-configured; demo mode never needs secrets and
never allows real uploads; demo keys are shared safely between processes."""

from __future__ import annotations

import threading

import pytest
from cryptography.fernet import Fernet

from publishing_studio.config import ConfigError, Settings, validate_settings


def _live(tmp_path, **over) -> Settings:
    base = dict(
        mode="live", data_dir=str(tmp_path), public_origin="https://studio.example",
        api_origin="https://studio.example", database_url="postgresql://u:strong-pass@db.example/p",
        token_encryption_keys=Fernet.generate_key().decode(), session_secret="x" * 40,
        google_client_id="cid", google_client_secret="cs",
        google_redirect_uri="https://studio.example/api/publishing/v1/channels/youtube/callback",
        r2_account_id="acct", r2_access_key_id="ak", r2_secret_access_key="sk", r2_bucket="bucket",
    )
    base.update(over)
    return Settings(**base)


def test_complete_live_configuration_is_accepted(tmp_path):
    assert validate_settings(_live(tmp_path)).mode == "live"


@pytest.mark.parametrize("override,needle", [
    ({"token_encryption_keys": ""}, "P4_TOKEN_ENCRYPTION_KEYS"),
    ({"token_encryption_keys": "not-a-key"}, "invalid Fernet key"),
    ({"session_secret": "short"}, "P4_SESSION_SECRET"),
    ({"database_url": "postgresql://publisher:local-dev-only@db/p"}, "demo password"),
    ({"google_client_secret": ""}, "Google OAuth"),
    ({"r2_bucket": ""}, "Cloudflare R2"),
    ({"public_origin": "http://studio.example",
      "google_redirect_uri": "http://studio.example/api/publishing/v1/channels/youtube/callback"}, "https"),
    ({"google_redirect_uri": "https://evil.example/cb"}, "same-origin callback"),
])
def test_live_mode_fails_closed(tmp_path, override, needle):
    with pytest.raises(ConfigError) as exc:
        validate_settings(_live(tmp_path, **override))
    assert needle in str(exc.value)
    assert "cs" not in str(exc.value).split()  # secret values are never echoed


def test_demo_mode_refuses_real_uploads(tmp_path):
    with pytest.raises(ConfigError):
        validate_settings(Settings(mode="demo", data_dir=str(tmp_path), allow_real_uploads=True))


def test_demo_keys_are_generated_once_and_shared(tmp_path):
    results: list[Settings] = []
    barrier = threading.Barrier(6)

    def boot():
        s = Settings(mode="demo", data_dir=str(tmp_path), token_encryption_keys="", session_secret="")
        barrier.wait()
        results.append(validate_settings(s))

    threads = [threading.Thread(target=boot) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({(s.token_encryption_keys, s.session_secret) for s in results}) == 1
    assert len(results[0].session_secret) >= 32
    assert sorted(p.name for p in tmp_path.iterdir()) == ["demo-keys.json"]  # no stray temp files
    again = validate_settings(Settings(mode="demo", data_dir=str(tmp_path), token_encryption_keys="",
                                       session_secret=""))
    assert again.session_secret == results[0].session_secret
