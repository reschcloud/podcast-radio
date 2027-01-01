# 0016 – Prune only when it can free enough storage

- Status: superseded by 0033
- Date: 2026-12-15

## Context

ADR 0013 deletes the oldest ready episodes until storage is OK again. It looks only at the
free space of the disk. When other files use the space, for example the backups that
`setup.sh update` writes into `backups/` on the same disk, deleting episodes cannot make
storage OK. The loop then deleted every eligible episode and storage stayed low.

## Decision

- Before it deletes anything, `feeds.prune_oldest_for_space` computes the shortfall (bytes
  missing until both the storage reserve and the 20 % rule are met) and the size of all
  eligible episodes (`feeds.prune_shortfall`). When the eligible episodes are smaller than
  the shortfall, it deletes nothing, logs a warning and sends the
  `storage_prune_insufficient` notification. Downloads stay paused.
- The red status dot also shows this case.
- `setup.sh` checks before every backup that the archive fits on the disk and stops with a
  message if not. It warns when the backup leaves less than 20 % of the disk free.
- Everything else from ADR 0013 stays: global and per-station switch, oldest first by
  `published_at` then id.

## Consequences

- The library is never emptied for nothing; the operator must free space by hand (for
  example delete old backups).
- When pruning can help, it still runs automatically as before.

## Alternatives considered

- **Exclude `backups/` from the calculation** – the backups use the same disk; ignoring
  them would not free space.
- **Keep the old behaviour and only warn** – loses the library in the case above.
