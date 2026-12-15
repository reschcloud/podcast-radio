# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import httpx

from app import updatecheck


def test_release_from_payload_validates():
    release = updatecheck.release_from_payload({"tag_name": "v1.2.3"})
    assert release is not None
    assert release.version == "1.2.3"
    assert release.url == "https://github.com/reschcloud/podcast-radio/releases/tag/v1.2.3"
    assert updatecheck.release_from_payload({"tag_name": "latest"}) is None
    assert updatecheck.release_from_payload({"tag_name": "v1.2.3.4"}) is None


def test_check_for_update_forced(isolated, monkeypatch):
    response = httpx.Response(
        200,
        json={"tag_name": "v9.9.9"},
        request=httpx.Request("GET", updatecheck.RELEASES_API),
    )

    def fake_get(url, **kwargs):
        assert kwargs["headers"]["User-Agent"].startswith("podcast-radio/")
        return response

    monkeypatch.setattr(updatecheck, "env_enabled", lambda: True)
    monkeypatch.setattr(updatecheck.httpx, "get", fake_get)
    from app.db import SessionLocal

    with SessionLocal() as db:
        updatecheck.load_preferences(db)
    assert updatecheck.check_for_update(force=True) == "available"
    notice = updatecheck.notice()
    assert notice is not None
    assert notice.version == "9.9.9"
    assert notice.command == "./setup.sh update"

    # Cached 24 h result is reused without another request.

    def fail(*args, **kwargs):
        raise AssertionError("HTTP request must not run")

    monkeypatch.setattr(updatecheck.httpx, "get", fail)
    assert updatecheck.check_for_update() == "recent"
