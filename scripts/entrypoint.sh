#!/bin/sh
# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2
#
# Container entrypoint: make the data directory writable for the app user, check the
# configuration with a readable error message, and start exactly one Uvicorn worker.
set -eu

DATA_DIR="${PODCAST_RADIO_DATA_DIR:-/data}"
mkdir -p "$DATA_DIR"
chown -R 1000:1000 "$DATA_DIR" 2>/dev/null || true

setpriv --reuid=1000 --regid=1000 --clear-groups python -m app.preflight
exec setpriv --reuid=1000 --regid=1000 --clear-groups \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers
