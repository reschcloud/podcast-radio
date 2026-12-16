# 0024 – Backups without media; the app downloads missing episodes again

- Status: accepted
- Date: 2026-12-16

## Context

ADR 0003 says that the backup hook archives all of `./data`, `.env` and `compose.yaml`
while the container is stopped. `./data` contains every downloaded episode under
`data/media`. On a small installation (Raspberry Pi) these are many gigabytes. `tar czpf`
compresses already compressed MP3 files and takes a long time with no progress output.
On a real installation, `./setup.sh update` stopped the app for more than 30 minutes this
way. Each backup also stores all media again on the same disk, so free space falls below
the storage guard (ADR 0009) and downloads stop. This happens on every update.

The episodes are not unique data: the database keeps the source URL of each one, and the
app can download it again. The database, settings and `.env` cannot be recreated.

## Decision

- `setup.sh` backups (`backup`, before `update`, before `rollback`, before `uninstall`)
  contain `data/` without `data/media` and `data/tmp` (`BACKUP_EXCLUDE`), plus `.env` and
  `compose.yaml`. The space check only counts what goes into the archive.
- A restore (`rollback`) deletes everything in `data/` except the excluded folders and
  unpacks the archive. `data/media` stays as it is. An older archive that still contains
  media is unpacked over it.
- At worker start, `feeds.reconcile_media` matches files and database: a ready episode
  without its file goes back to `pending` (attempts reset, ADR 0018) and the worker
  downloads it again. A `*.mp3` file in a station folder that no episode refers to, and a
  station folder without a station, are deleted. Other files are not touched.

This replaces the backup content in ADR 0003. The rest of ADR 0003 stays valid.

## Consequences

- Backups are small (database, pre-migration copies, configuration). The update stops the
  app for seconds, not minutes.
- After a loss of `data/media` or a restore on a new server, the app downloads the episodes
  again. Episodes that the feed no longer offers are lost. The README says this.
- After a rollback, episodes downloaded since the backup are deleted at the next start
  because the restored database does not know them.
- The first update to a version with this rule still runs the old `setup.sh` for its
  backup, because the script is renewed after the backup.

## Alternatives considered

- **Keep media, but without gzip (`tar cpf`)** – faster, but still copies gigabytes and
  doubles the space used on the same disk.
- **Media as hard links or incremental backup (rsync)** – saves space, but needs tools and
  rules that the shared setup.sh contract does not have; a hard link is no backup against
  disk failure anyway.
- **Ask on each update whether to include media** – one more question for something the
  operator rarely wants; a separate copy of `data/media` is still possible by hand.
