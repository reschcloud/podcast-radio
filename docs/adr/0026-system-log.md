# 0026 – System log in Settings

- Status: accepted
- Date: 2026-12-22

## Context

Operators could see feed errors only on a station page and storage or worker problems
only in the container log. Sign-in failures, station changes, pruned episodes and
conversion failures were not visible together in the web interface.

## Decision

- A new table `events` stores time, kind, level and JSON data for each event (migration
  0007). Events are kept for 30 days and at most 5000 rows; a busy installation deletes
  older rows when a new event is written.
- The server records sign-ins (success, failure, lockout, sign-out), station changes
  (add, edit, switch on/off, delete, retry failed downloads), feed failures and
  recoveries, final download and conversion failures, queued conversions, storage
  warnings (low, OK again, pruned, pruning insufficient), worker errors, new releases
  and app starts. Events never contain passwords, tokens or feed URLs with secrets.
- Settings shows a closed card "System log" listing the events of the last 30 days,
  newest first, with localized text, a level icon and local time. Text is translated
  when the page is shown.
- A failed event write logs a warning and never breaks the action that caused it.

## Consequences

- The database gets a small bounded table; one extra write per recorded action.
- Changing the interface language also changes the text of existing entries.
- Error details are truncated to a few hundred characters. Detailed traces stay in the
  container log.

## Alternatives considered

- **Read the container log** – not structured, not localized and not available through
  the web interface without extra privileges.
- **Keep events in memory** – lost at every restart and update, so the history of feed
  errors and sign-ins would be short.
