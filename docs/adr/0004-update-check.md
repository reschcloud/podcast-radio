# 0004 – Detect new releases and inform the user

- Status: accepted
- Date: 2026-12-15

## Context

Self-hosted apps are rarely updated if nobody notices new releases. An automatic update
would be convenient but takes control away from the operator and can break an
installation unattended.

## Decision

Podcast Radio follows STANDARD.md, section 4:

- At most once every 24 hours it asks
  `https://api.github.com/repos/reschcloud/podcast-radio/releases/latest` (in the server's
  background worker; one request for all clients). Timeout 5 s; offline it stays silent.
- It sends nothing except the standard headers and `User-Agent: podcast-radio/<version>`.
- Off switch: `PODCAST_RADIO_UPDATE_CHECK=false` in `.env` and the switch in
  Settings → Updates (the env switch wins).
- The installed version is always shown in the footer. A newer release adds a dot there and
  a hint with a link to the release notes and the command `./setup.sh update`. The hint can
  be dismissed per version in the browser (stored in `localStorage`).
- Development builds (no `X.Y.Z` version) do not check. Nothing is installed automatically.

## Consequences

The release workflow must publish the GitHub release only after the artifacts exist.

## Alternatives considered

- **Automatic updates** (Watchtower and similar) – unattended schema migrations and no
  backup before the update.
- **No check** – operators miss security fixes.
