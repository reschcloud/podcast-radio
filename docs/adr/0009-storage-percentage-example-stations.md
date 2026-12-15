# 0009 – Storage percentage threshold, player warning and example stations

- Status: accepted
- Date: 2026-12-15

## Context

ADR 0008 introduced a storage guard based only on a fixed MB reserve. On large volumes that
reserve is negligible until the disk is nearly full, and listeners had no visible warning in
the player. Fresh installations also looked empty because no example podcasts were present.

## Decision

- The storage guard in `app/feeds.py` (`storage_info`, `storage_low`) is low when free space
  is below `PODCAST_RADIO_MIN_FREE_MB` **or** below 20 % of the volume (`MIN_FREE_PERCENT`).
  The default reserve is reduced to 100 MB; existing `.env` values are kept.
- The player page shows the warning "Low disk space – new downloads are paused." when the
  storage guard is low (> 80 % used or below the MB reserve). The admin pages use the same
  `storage_info()` result.
- `app/seed.py` adds two disabled example stations (Photography Matters, Audiodump) once to
  an empty station table on first start (`example_stations_seeded` setting). Existing
  installations and stations are not touched; disabling them keeps Mix and the worker idle
  until the operator enables them.
- This replaces the storage-guard details of ADR 0008; the rest of ADR 0008 stays valid.

## Consequences

- Existing installations keep their configured `PODCAST_RADIO_MIN_FREE_MB`; the percentage
  rule applies additionally.
- Example stations can be edited, enabled or deleted like normal stations; the one-time seed
  flag prevents re-adding them after deletion.
- The player warning is driven by the same condition as the download guard, so operators see
  why downloads are paused.
