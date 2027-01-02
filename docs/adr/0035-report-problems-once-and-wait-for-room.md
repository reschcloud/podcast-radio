# 0035 – Report a lasting problem once, and wait for room without requests

- Status: accepted
- Date: 2027-01-02

## Context

An episode that did not fit into the storage was tried again every 15 minutes. Each try asked the
server of the publisher, and every 60 minutes (the cooldown of ADR 0015) the operator got the same
message, without end. The text said "storage low" although the storage was not low: only this
episode was too large for the room above the reserve. A full disk, a dead feed and a background
error also sent one message per hour for as long as they lasted. When the server did not tell the
size, or the MP3 was larger than the source, the app downloaded the whole file on each try.

## Decision

- `notify.py` knows two kinds of messages. The state is in `notification_state`, so a restart does
  not repeat them.
  - **Conditions** (`condition_started`, `condition_ended`): one message when the problem starts,
    then silence until it is over. Keys: `storage`, `feed:<station>`, `worker`.
  - **Single events** (`notify_disruption`): one message per key and 60 minutes, as before. The
    next message gives the number of those held back.
- A condition that comes back within 60 minutes is reported after them, if it still lasts.
- Low storage is over when 10 % more than the reserve is free. A feed is reported after the second
  failure in a row. A background error is over after 10 good passes.
- After a failed delivery the app does not contact Telegram for 15 minutes.
- An episode that does not fit keeps `episodes.needed_bytes`. `process_pending` checks this size
  locally, with the deletion rules of ADR 0033, and contacts the server only when it fits. If the
  size was not known before, the app stores a value that is larger than the room of the last try.
- Only the first waiting episode of a station is reported (`nofit:<station>`, system log
  `episode_no_room`), with the needed and the available size.
- Before each conversion the app estimates the MP3 from the length of the source and makes room
  for it, also for uploaded files.
- The stream cache (ADR 0034) deletes only episodes that are older than the one it loads. An
  episode that fails for a lasting reason is skipped for 6 hours.
- `_plan_room` does not choose the live and the next episode of stations with listeners.
- The episode limit applies before new feed entries are added. Entries without a date keep the
  order of the feed.

## Consequences

- No reminder: a problem that lasts for weeks sends one message. The system log and the red dot
  keep showing it.
- If a publisher replaces a waiting episode by a smaller file, the app notices it only when the
  old size fits or the operator queues the episode again.
- An older, smaller episode can still use the room that a newer, larger one waits for.
- This changes the cooldown rule of ADR 0015 and the fixed retry of ADR 0033.

## Alternatives considered

- **Longer cooldown (for example 24 hours)** – still repeats what the operator knows already.
- **Mark an episode that does not fit as failed** – it would not load by itself when there is room.
- **Hold back all older episodes while a newer one waits** – one very large episode would stop the
  station for good.
