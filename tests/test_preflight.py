# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from app import preflight
from app.config import Settings


def test_preflight_rejects_short_password(monkeypatch, capsys):
    settings = Settings(
        secret_key="a-very-long-secret-key-that-is-long-enough",
        admin_user="admin",
        admin_password="short",
        allow_insecure_defaults=False,
    )
    monkeypatch.setattr(preflight, "get_settings", lambda: settings)
    assert preflight.main() == 1
    error = capsys.readouterr().err
    assert "Podcast Radio cannot start" in error
    assert "PODCAST_RADIO_ADMIN_PASSWORD" in error
    assert "Traceback" not in error


def test_preflight_accepts_valid_configuration(monkeypatch, capsys):
    settings = Settings(
        secret_key="a-very-long-secret-key-that-is-long-enough",
        admin_user="admin",
        admin_password="a-long-enough-password",
        allow_insecure_defaults=False,
    )
    monkeypatch.setattr(preflight, "get_settings", lambda: settings)
    assert preflight.main() == 0
    assert capsys.readouterr().err == ""
