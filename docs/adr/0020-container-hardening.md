# 0020 – Container hardening and trusted proxies

- Status: accepted
- Date: 2026-12-15

## Context

The container ran with Docker's default capabilities, a writable root file system and no
limits. With the port bound to 127.0.0.1, a reverse proxy on the host reaches the
container through the Docker gateway, so every client had the gateway address: the login
limit (5 failures per minute) could lock out the operator for everyone, and the session
cookie was not marked Secure behind an HTTPS proxy unless the operator set
`PODCAST_RADIO_COOKIE_SECURE=true`.

## Decision

- `compose.yaml`: `read_only: true` with a `tmpfs` for `/tmp`, `no-new-privileges`,
  `cap_drop: ALL` and only `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETGID`, `SETUID` back (the
  entrypoint needs them to fix the owner of `data/` and to switch to uid 1000), `pids_limit`
  256, `mem_limit` 1 GB, json-file logs limited to 3 × 10 MB.
- The base image is pinned by digest; GitHub Actions are pinned by commit SHA. Dependabot
  updates both.
- The entrypoint trusts `X-Forwarded-For`/`-Proto` from 127.0.0.1 and the Docker gateway
  (`--forwarded-allow-ips`), or from the list in `PODCAST_RADIO_TRUSTED_PROXIES`.
- The session cookie gets `Secure` automatically on HTTPS requests.
- The login limit counts only failed logins per client address; a successful login clears
  it.
- The entrypoint runs `chown -R` on `data/` only when a file there has another owner.

## Consequences

- Operators with their own changes in `compose.override.yaml` that write outside `/data`
  need a `tmpfs` or volume for that path.
- A process on the Docker host can set `X-Forwarded-For`; this is accepted, the host is
  trusted anyway.

## Alternatives considered

- **Trust every proxy (`*`)** – with `PODCAST_RADIO_BIND=0.0.0.0` any client could fake
  its address.
- **Rootless image without entrypoint chown** – existing installations have files owned by
  root in `data/`.
