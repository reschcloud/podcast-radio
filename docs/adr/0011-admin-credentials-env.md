# 0011 – GUI credentials in .env, plain text (like Webcam Manager)

- Status: superseded by 0029
- Date: 2026-12-15

## Context

Podcast Radio 0.1/0.2 created an admin account in SQLite with a scrypt hash and a CLI
(`python -m app.cli init-admin/set-password`). The operator prefers the simpler Webcam
Manager approach: username and password in `.env` as plain text, read on start, easy to
change without a CLI.

## Decision

- `PODCAST_RADIO_ADMIN_USER` (default `admin`) and `PODCAST_RADIO_ADMIN_PASSWORD` live in
  `.env` and are read on every start/request. `.env.example` has `change-me` as password,
  which `setup.sh fill_secrets` replaces with a random value on install/update;
  `hook_configure_env` asks for username and an optional custom password; backups include
  `.env` (already chmod 600).
- Startup fails closed if the password is empty, `admin`, `change-me` or shorter than 12
  characters, or the secret key is insecure, unless
  `PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS=true` (development/tests only).
- Login compares username/password with constant-time HMAC compare; sessions store the
  username and a keyed fingerprint of the password. Changing either value in `.env` and
  restarting signs everyone out. The Settings page no longer contains a password-change form.
- Migration 0003 drops the unused SQLite `users` table; `app/cli.py` is removed.
- This supersedes the admin-account details of ADR 0003.

## Consequences

- The password is visible to anyone who can read `.env`/backups, matching Webcam Manager
  (ADR 0037 there); file permissions and backup security matter.
- Updating from 0.2.0 adds the new keys from `.env.example`; `setup.sh` replaces the
  `change-me` password with a random one and prints the new login in `hook_after_update`.
- No password reset CLI is needed; edit `.env` and run `docker compose up -d`.

## Alternatives considered

- **Keep DB hashes + CLI** – more moving parts and the operator explicitly asked for the
  Webcam Manager style plain-text `.env` credentials.
- **Admin UI password change writing back to `.env`** – fragile inside containers (file
  ownership, bind mount, restart); editing `.env` is simpler and explicit.
