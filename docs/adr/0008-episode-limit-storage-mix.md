# 0008 – Episode limit, storage guard and Mix station

- Status: accepted
- Date: 2026-12-15

## Context

Podcast feeds can be very long and the data volume on a Raspberry Pi is small. Downloading
every episode of every feed would fill the disk and make the station list grow without
bound. With several stations, listeners also want one shuffled stream across all of them.

## Decision

- **Episode limit:** The Settings page stores `episode_limit` (default 20, `0` = unlimited)
  in the `settings` table. It applies per normal station: after each feed refresh, on
  startup/worker start and when the value is saved, `feeds.enforce_episode_limits` keeps
  only the newest `N` episodes (by `published_at`, then id) and deletes older rows and
  their media files. Episode rows beyond the limit are never queued for download.
- **Storage guard:** `PODCAST_RADIO_MIN_FREE_MB` (default 500) is the hard reserve. It is
  checked before a download starts, every MiB while streaming the source file, while
  ffmpeg transcodes (process killed if the reserve is crossed) and before each pending
  episode in the worker. A crossed reserve during a download returns the episode to
  `pending` instead of `failed`, so it resumes automatically once space is free. Temp files
  are cleaned at worker start and the admin station list/settings page show the current
  free space and warn when downloads are paused.
- **Mix station:** A virtual station with slug `mix` (`stations.is_mix = true`) exists while
  more than one normal station is enabled and is removed when only one remains. It has no
  feed or episodes of its own; `playback.ready_ids` for the Mix station returns the ready
  episodes of all enabled normal stations, and the existing per-station live timeline,
  prebuffer and reconnect logic serves `/stream/mix.mp3` without a second streaming path.
  The slug `mix` is reserved for normal stations and the Mix station is hidden from the
  station management list.
- The daily update check stays enabled by default (`PODCAST_RADIO_UPDATE_CHECK=true`).

## Consequences

- Lowering the limit deletes downloaded files immediately; existing running streams drop
  removed future entries lazily because playback rebuilds/skips them from the ready set.
- Pruning is based on publication date; episodes without a date sort after dated ones and
  are removed first.
- Mix playback order changes when a station is enabled/disabled or its media is pruned;
  listeners reconnect at the live position of the new ready set.
- The free-space reserve protects the volume but cannot guarantee an individual very large
  file fits if the filesystem itself fails mid-write; ffmpeg/download errors still mark
  that episode failed.
