# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Container preflight: check configuration before Uvicorn starts.

Prints a concise, readable error instead of a Python traceback when .env is incomplete
(e.g. a too-short GUI password), so setup.sh and `docker compose logs` show what to fix.
"""

from __future__ import annotations

import sys

from .config import get_settings


def main() -> int:
    try:
        settings = get_settings()
    except Exception as exc:
        print(f"Podcast Radio cannot start: invalid configuration: {exc}", file=sys.stderr)
        return 1
    if settings.insecure_reasons and not settings.allow_insecure_defaults:
        print("Podcast Radio cannot start: insecure configuration", file=sys.stderr)
        for reason in settings.insecure_reasons:
            print(f"  - {reason}", file=sys.stderr)
        print(
            "Fix PODCAST_RADIO_ADMIN_PASSWORD (at least 12 characters) and "
            "PODCAST_RADIO_SECRET_KEY in .env, then run: docker compose up -d",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
