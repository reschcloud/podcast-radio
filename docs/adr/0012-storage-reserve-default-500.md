# 0012 – Storage reserve default back to 500 MB

- Status: superseded by 0014
- Date: 2026-12-15

## Context

ADR 0009 lowered the default storage reserve to 100 MB and added the 20 % free rule. The
operator prefers the more conservative 500 MB default again while keeping the 20 % rule.

## Decision

- `PODCAST_RADIO_MIN_FREE_MB` defaults to 500 MB for new installations (`.env.example` and
  `Settings.min_free_mb`). Existing `.env` files keep their configured value.
- The 20 % free threshold (`MIN_FREE_PERCENT`) and the player warning stay unchanged.
- This amends the default value from ADR 0009; the storage guard logic itself is unchanged.

## Consequences

- Fresh installations pause downloads with more absolute headroom; on large disks the 20 %
  rule usually triggers earlier.
- Operators who want the old smaller reserve set `PODCAST_RADIO_MIN_FREE_MB=100` in `.env`.
