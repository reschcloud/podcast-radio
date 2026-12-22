# 0027 – System load bars and performance charts in Settings

- Status: accepted
- Date: 2026-12-22

## Context

The top bar already showed a speedometer tooltip with current CPU, memory and
temperature (ADR 0022), but the operator could not see how the system behaves over a
day or a month, and storage usage was only a single progress bar in Settings. The
browser loads nothing from third parties and the CSP forbids inline script and style
attributes, so no chart library can be used.

## Decision

- The worker samples the system every 5 minutes into the new `stats` table (migration
  0007): CPU use from `/proc/stat` since the previous sample, load average, memory in
  use (cgroup limit applies inside the container, page cache is not counted),
  temperature and storage use. Rows older than 31 days are deleted once an hour.
- Settings shows one card "System load" with current usage bars (storage, memory, CPU,
  temperature if readable) and four charts: CPU %, memory %, temperature °C and storage
  %. The range switch shows 24 hours (5-minute lines, hourly marks) or 30 days (hourly
  lines, daily marks). One measure per chart, no second axis.
- `app/charts.py` computes the geometry and `app/templates/_charts.html` draws SVG with
  no script or style attribute. Each point has a `<title>` as tooltip. There is no
  value table (the charts stay short on a phone).
- Days and hours follow the configured time zone (`TZ`).
- Current values are read live where possible; CPU falls back to the load-average
  figure of `activity.system_load()` until the first stored sample exists.

## Consequences

- Figures start with the update; earlier times have no data. The page says so while no
  samples exist.
- Storage grows by about 288 rows per day (a few MB per year with the 31-day limit).
- Sampling lives in the existing worker tick, so the app keeps one background thread.

## Alternatives considered

- **A chart library** – must be shipped and allowed in the CSP; these charts need no
  interaction beyond tooltips.
- **Only in-memory history** – lost on every restart and update, and not available for
  30 days.
- **A separate sampling thread** – another thread in a process that is built around one
  worker thread; the worker tick is already frequent enough.
