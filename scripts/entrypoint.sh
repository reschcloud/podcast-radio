#!/bin/sh
# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2
#
# Container entrypoint: make the data directory writable for the app user, check the
# configuration with a readable error message, and start exactly one Uvicorn worker.
set -eu

DATA_DIR="${PODCAST_RADIO_DATA_DIR:-/data}"
mkdir -p "$DATA_DIR"
# Change the owner only when a file has a wrong owner: chown -R over a large archive on
# every start is slow.
if [ -n "$(find "$DATA_DIR" ! -user 1000 -print -quit 2>/dev/null)" ]; then
  chown -R 1000:1000 "$DATA_DIR" 2>/dev/null || true
fi

# Proxies whose X-Forwarded-For/-Proto headers are trusted. A reverse proxy on the host
# reaches the container through the Docker gateway, so trust it by default; without this
# every client has the gateway address and the login limit would lock out everyone.
default_gateway() {
  awk '$2 == "00000000" { print $3; exit }' /proc/net/route 2>/dev/null \
    | sed -n 's/^\(..\)\(..\)\(..\)\(..\)$/0x\4 0x\3 0x\2 0x\1/p' \
    | { read -r a b c d && printf '%d.%d.%d.%d' "$a" "$b" "$c" "$d"; } || true
}
TRUSTED="${PODCAST_RADIO_TRUSTED_PROXIES:-}"
if [ -z "$TRUSTED" ]; then
  TRUSTED="127.0.0.1"
  GATEWAY="$(default_gateway)"
  if [ -n "$GATEWAY" ]; then
    TRUSTED="$TRUSTED,$GATEWAY"
  fi
fi

setpriv --reuid=1000 --regid=1000 --clear-groups python -m app.preflight
exec setpriv --reuid=1000 --regid=1000 --clear-groups \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 \
  --proxy-headers --forwarded-allow-ips "$TRUSTED"
