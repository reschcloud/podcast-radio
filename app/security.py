# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import hashlib
import hmac

from .config import Settings


def derive_key(secret: str, purpose: str, length: int = 32) -> bytes:
    return hmac.new(
        secret.encode("utf-8"), f"podcast-radio-v1:{purpose}".encode(), hashlib.sha256
    ).digest()[:length]


def session_secret(secret: str) -> str:
    return derive_key(secret, "session-signing").hex()


def password_fingerprint(settings: Settings) -> str:
    """Short keyed tag of the GUI password, stored in each session.

    A changed PODCAST_RADIO_ADMIN_PASSWORD changes the tag, so every existing session ends
    at its next request. The keyed HMAC reveals nothing about the password.
    """
    key = derive_key(settings.secret_key, "password-fingerprint")
    return hmac.new(key, settings.admin_password.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
