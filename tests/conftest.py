# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_TEST_DATA = Path(tempfile.mkdtemp(prefix="podcast-radio-tests-"))
os.environ["PODCAST_RADIO_DATA_DIR"] = str(_TEST_DATA)
os.environ["PODCAST_RADIO_SECRET_KEY"] = "test-secret-key-that-is-long-enough-for-tests"
os.environ["PODCAST_RADIO_ADMIN_USER"] = "admin"
os.environ["PODCAST_RADIO_ADMIN_PASSWORD"] = "password12345"
os.environ["PODCAST_RADIO_WORKER_ENABLED"] = "false"
os.environ["PODCAST_RADIO_UPDATE_CHECK"] = "false"
os.environ["PODCAST_RADIO_TZ"] = "UTC"
os.environ["PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS"] = "true"
os.environ["PODCAST_RADIO_PREBUFFER_SECONDS"] = "5"
os.environ["PODCAST_RADIO_BITRATE"] = "64k"
os.environ["PODCAST_RADIO_CHANNELS"] = "1"

from app import appsettings  # noqa: E402
from app.config import reset_settings  # noqa: E402
from app.db import SessionLocal, reset_engine, run_migrations  # noqa: E402


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PODCAST_RADIO_DATA_DIR", str(tmp_path))
    reset_settings()
    reset_engine()
    run_migrations()
    with SessionLocal() as db:
        appsettings.seed_defaults(db)
    yield tmp_path
    reset_engine()
    reset_settings()


@pytest.fixture
def client(isolated):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.web import auth

    auth._attempts.clear()
    with TestClient(app) as test_client:
        yield test_client
    auth._attempts.clear()
