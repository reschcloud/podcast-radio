# 0015 – Telegram notifications and status dots

- Status: accepted
- Date: 2026-12-15

## Context

Podcast Radio runs unattended. Feed errors, failed downloads and a full disk were visible
only in the admin GUI and the container log, so the operator noticed them late. A new
outbound channel needs a decision under STANDARD.md section 11.3: data may leave the server
only through channels that an admin sets up.

## Decision

- **Telegram** is the notification channel. The bot token and chat ID are settings in the
  database (`telegram_bot_token`, `telegram_chat_id`), set in Settings → Telegram. Empty
  values switch notifications off; there is no default and nothing is sent before the admin
  sets both values.
- The token is **write-only** in the GUI: the page never contains it. An empty token field
  keeps the stored token; a separate switch deletes token and chat ID. A "Send test
  message" button checks the configuration.
- `notify.notify_disruption(key, message)` sends at most one message per key every
  60 minutes (`notification_state` setting). Keys: feed and download errors per station,
  low storage, pruned episodes, pruning that cannot free enough storage, worker errors.
- The token is part of the Telegram API URL, so the `httpx`/`httpcore` loggers stay at
  WARNING and notification errors log only the exception type.
- **Status dots** in the top bar show the same conditions in the GUI: orange for pending
  downloads, a new release or recently pruned episodes; red when storage is low and
  downloads are blocked. Only a signed-in operator sees them; they link to the station list.

## Consequences

- The token is stored in plain text in SQLite and is part of every backup of `data/`.
  Whoever can read `data/` or a backup can use the bot.
- A message can contain station and episode titles and short error texts; nothing else
  about the installation.
- Listeners do not see status dots they cannot act on.

## Alternatives considered

- **E-mail** – needs SMTP settings and a mail account; more setup for a household install.
- **Webhook (generic URL)** – flexible, but the operator must run a receiver.
- **Token in `.env`** – the first version did this; a restart was needed for every change
  and the GUI could not test it.
