# 0013 – Prune oldest episodes on low storage (global and per station)

- Status: superseded by 0033
- Date: 2026-12-15

## Context

The storage guard paused downloads when the reserve or 20 % threshold was reached. On a
small volume this can block new episodes forever even though old episodes could be removed.
The operator wants the app to discard the oldest episodes instead, with a global switch in
Settings and a per-station switch (both default on).

## Decision

- Global setting `prune_on_low_storage` in the `settings` table (default `true`, Settings →
  Episodes and storage). Per-station column `stations.prune_on_low_storage` (default `true`,
  migration 0004) is shown in the station form while the global option is enabled; when the
  global option is off the per-station value is kept but inactive.
- When a pending episode exists and `storage_info().low` is true, `process_pending` calls
  `feeds.prune_oldest_for_space` if the global option is on: it deletes the oldest ready
  episode (by `published_at`, then id) of stations with the per-station option on, removes
  its file and repeats until storage is OK again or no eligible episode remains. If pruning
  is off or no eligible episode remains, downloads stay pending as before.
- Pruning only runs when there is pending work; it does not delete episodes on an idle
  system.

## Consequences

- Disabled stations also count as prune candidates while their per-station option is on;
  operators who want to keep a station's archive turn the per-station option off.
- Currently playing streams may lose a future episode from the live playlist; playback
  skips/rebuilds from the remaining ready episodes.
- `tests/test_features.py` covers oldest-first pruning, opt-out stations and the global
  switch.
