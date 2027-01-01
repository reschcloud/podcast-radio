# 0032 – Stations with own files, uploaded in the browser

- Status: accepted
- Date: 2027-01-01

## Context

Some audio has no podcast feed (own recordings, old archives). Operators want to play it as
a station. Every episode so far came from a feed: the app could delete it at any time and
download it again. Uploaded files do not have this safety net. The container has a read-only
file system with a small `/tmp` in RAM, and reverse proxies often limit the request body (the
README example for nginx allows 2 MB).

## Decision

- A station without a feed URL (and without `is_mix`) is a station with own files
  (`Station.own_files`). The type is chosen when the station is added and does not change.
- The browser sends each file in parts of 1 MB as raw request bodies
  (`POST /admin/stations/{id}/upload`, CSRF token in the `X-CSRF-Token` header).
  `app/uploads.py` collects them in `data/tmp/<id>.part`. The server answers with the number of
  bytes it has, so the browser continues after an error.
- The complete file becomes `data/media/<station id>/<id>.upload` and a pending episode with
  the source `upload:<id>`. The worker converts it with the same limits as a download, and
  before it starts a download. The original is deleted after the final result only.
- The app never deletes uploaded episodes automatically: no episode limit, no low-storage
  deletion. The operator deletes them one by one on the station page.
- A missing file makes the episode `failed`, not `pending`. A failed conversion to another
  format keeps the existing file.

## Consequences

- Uploads work behind proxies without a configuration change and survive short dropouts and
  restarts of the app (after the last part).
- Backups still contain no media (ADR 0024). The upload form tells the operator to keep a copy.
- The upload needs JavaScript.
- Many uploaded files can fill the storage up to the reserve; then uploads and downloads stop.

## Alternatives considered

- **Multipart form upload** – the framework buffers the file in `/tmp` (RAM), and proxies reject
  large bodies.
- **A folder on the server that the app watches** – needs shell access and rules for file
  owners in the container.
- **Uploads to feed stations too** – mixes episodes that the app may delete with episodes that
  it must keep.
