# 0033 – Each station decides whether its old episodes make room for new ones

- Status: accepted
- Date: 2027-01-01

## Context

ADR 0013 had a global switch and a switch per station. Two switches for one thing were hard to
understand, and it was not defined what happens when a download for station X needs room while
only stations Y and Z allow deletion. Two faults came on top:

- The app deleted the database row together with the file. The feed still listed the episode,
  so the next refresh added and downloaded it again, and the app deleted it again.
- Downloads started with the oldest episode, which is also the first one to be deleted.

## Decision

- There is no global switch. `stations.prune_on_low_storage` means: old episodes of this station
  may be deleted for any newer episode, also of another station. Migration 0009 switches it off
  on all stations when the global switch was off.
- Who gives (`feeds._plan_room`): first the station that needs the room, if its switch is on.
  Then, episode by episode, the station with the switch on that uses the most storage. Each
  station gives its oldest episode first.
- What stays: everything of stations with the switch off, uploaded files (ADR 0032), the 3 newest
  episodes of each station (`MIN_KEPT_EPISODES`), and every episode that is not older than the
  one that needs the room.
- The plan is complete before anything is deleted. When it cannot free enough, the app deletes
  nothing (rule of ADR 0016) and the download waits.
- `feeds.make_room` runs when storage is already low and again when the server has answered with
  the size of the file, before the first byte. It needs twice that size, because the original and
  the MP3 exist at the same time for a moment.
- Deleted episodes keep their row with the status `deleted`, so a refresh does not bring them
  back. The operator can download them again on the station page. `stations.auto_deleted` counts
  downloaded episodes that the episode limit or low storage deleted.
- Downloads start with the newest episode. An older one that does not fit gets the status
  `deleted` when its station has the switch on and has 3 newer episodes ready. Else it waits and
  the app tries again after 15 minutes.

## Consequences

- A station with the switch off can grow at the cost of the others, down to their 3 newest
  episodes. The episode limit still applies to it.
- With the switch off on all stations, downloads stop at the reserve, as before.
- `deleted` rows count for the episode limit until newer episodes push them out.
- After a rollback to an older version, the next refresh adds the deleted episodes again.

## Alternatives considered

- **Each station deletes only its own episodes** – new episodes of a protected or new station
  would wait although other stations offer old ones.
- **Always the oldest episode of all stations** – empties a podcast that is no longer published
  first, also when another station uses most of the storage.
- **A fixed storage share per station** – more settings, and it wastes storage of small stations.
