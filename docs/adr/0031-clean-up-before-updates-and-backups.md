# 0031 – setup.sh cleans up before it writes

- Status: accepted
- Date: 2026-12-27

Supplements ADR 0003 and ADR 0024.

## Context

`setup.sh` deleted old backups and images only after a successful update, so failed updates
could fill the disk. An interrupted backup kept its final name: a rollback chose it, deleted
the data and only then failed. A full disk could leave `.env` empty.

## Decision

Podcast Radio adopts "clean up first" of the project standard 1.10 (section 3):

- Before a backup, interrupted archives and those above `KEEP_BACKUPS` (7, all types) are
  deleted. The newest `pre-update-*` archive always stays for the rollback.
- Before an update, images of this app other than the installed and the new version are
  deleted without a question. Images of other apps are never touched. With less than 500 MB
  free, the update stops before it changes anything.
- Archives get their final name only when they are complete. A rollback checks the archive
  before it deletes data.
- `.env` is replaced by a rename, never emptied and written again.
- `BACKUP_EXCLUDE` (ADR 0024) stays: episodes are neither in the archive nor deleted.

## Consequences

- The old image is gone after the next update, not after a question.
- Who wants to keep more backups copies them to another place.

## Alternatives considered

- **Clean up only after a success:** the previous solution; it does not help after failures.
