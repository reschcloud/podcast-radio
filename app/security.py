# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from .config import Settings


def derive_key(secret: str, purpose: str, length: int = 32) -> bytes:
    return hmac.new(
        secret.encode("utf-8"), f"podcast-radio-v1:{purpose}".encode(), hashlib.sha256
    ).digest()[:length]


def session_secret(secret: str) -> str:
    return derive_key(secret, "session-signing").hex()


def password_fingerprint(settings: Settings, password_hash: str) -> str:
    key = derive_key(settings.secret_key, "password-fingerprint")
    return hmac.new(key, password_hash.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def hash_password(password: str, salt: bytes | None = None) -> str:
    """scrypt password hash in a self-describing format."""
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return "scrypt$16384$8$1${}${}".format(
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = encoded.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def random_password(length: int = 20) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))
