# 0036 – Keep unusable uploads and unassigned files for a week

- Status: accepted
- Date: 2027-01-02

## Context

ADR 0024 lets the worker delete media files that no episode refers to, because the feed can bring
them back. Uploaded files (ADR 0032) have no feed. They were lost at once when `data/media` was
missing during one start, after a restore of an older backup, and when a conversion failed for a
reason that has nothing to do with the file (full disk, timeout, no memory). On the other hand,
nothing may collect in `data/` without a limit.

## Decision

- A failed conversion keeps the original (`.upload`). The station page offers to convert failed
  files again. 7 days after the last failed conversion (`feeds.KEEP_UNUSABLE_DAYS`) the worker
  deletes the episode and the file. The station page and the Telegram message say so.
- An uploaded episode without its file gets the status `failed` and keeps its file name. When the
  file is back, `feeds.reconcile_media` makes the episode ready again.
- `reconcile_media` deletes unknown files at once only in the folders of feed stations. Unknown
  files of stations with own files, and folders of unknown stations, move to
  `data/media/unassigned/<station id>/`. They move because SQLite can use an ID again, and a new
  episode would overwrite the file. The worker deletes them after 7 days.
- The worker deletes the parts of an upload that nobody continued for 24 hours.
- The clean-up runs once per hour (`uploads.delete_unusable`). It never deletes converted uploads
  that belong to an episode.

## Consequences

- There is one week to correct a fault. After it, the file is gone.
- `data/media/unassigned/` can also contain old podcast episodes of stations that a restored
  backup does not know.
- This changes the clean-up rule of ADR 0024.

## Alternatives considered

- **Delete the original when ffmpeg rejects it** – ffmpeg gives the same kind of error for a bad
  file and for a fault of the system.
- **Keep the files until the operator deletes them** – they collect without anybody noticing.
- **Leave unknown files where they are** – a new episode or station can get the same ID.
