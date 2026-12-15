# 0017 – Limits for feeds and audio from third parties

- Status: accepted
- Date: 2026-12-15

## Context

Feeds and audio files come from hosts that third parties control. The server fetched them
without a size limit, with a timeout only per read, with unlimited redirects, to any
address, and gave the files to ffmpeg with all input formats and protocols enabled. A
broken or hostile host could fill the memory, block the single worker thread, make the
server send requests into the home network, or reach parts of ffmpeg that podcasts never
need.

## Decision

- **Addresses:** every request for a feed or an audio file, also every redirect, is checked
  (`feeds.check_public_host` as an httpx request hook). Loopback, private, link-local,
  shared, reserved and multicast addresses are refused. The setting
  `allow_private_networks` (Settings → Stream and storage, default off) allows them for a
  feed server in the home network.
- **Size and time:** feed pages are read in chunks with at most 20 MB and 120 s per page
  (`feeds.read_limited`). Downloads stop at 2 GB and after 2 hours (longer when the
  download limit makes the planned time longer). At most 5 redirects.
- **ffmpeg** reads the source with `-protocol_whitelist file` and
  `-format_whitelist mp3,mov,aac,ogg,matroska,wav,flac,asf`; ffprobe reads our own MP3
  with `mp3` only. ffmpeg's error output goes to a temporary file, not a pipe.

## Consequences

- Feeds on a server in the home network need the setting; the error message says so.
- Podcasts in other containers (rare) fail with a clear ffmpeg error.
- DNS rebinding between the check and the connection remains possible; the check stops the
  usual case of a feed that links to a local address.

## Alternatives considered

- **No check, rely on the network** – the server often runs in the home network itself.
- **Fixed allow-list of hosts** – podcasts use many CDNs; not maintainable.
