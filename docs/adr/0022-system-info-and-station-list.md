# 0022 – System info in the top bar and station list controls

- Status: accepted
- Date: 2026-12-16

## Context

ADR 0021 put a download arrow, a stream arrow and a load-speedometer into the top bar.
The operator wants more useful live information: the download arrow showed transcoding as
a download, the tooltip lacked the current traffic and queue length, the stream arrow was
easy to confuse with upload traffic, and the speedometer disappeared while the system was
idle even though CPU, memory, temperature and transcoding state are useful at a glance.
On the station list, the on/off badge and button were less clear than the switches in
Settings, and the page only changed after a manual reload.

## Decision

- The download arrow is shown only while audio bytes arrive; it hides during MP3
  transcoding. Its tooltip shows the current incoming rate in Mbit/s (averaged over a
  short window) and the number of pending downloads. Download limits in Settings use
  Mbit/s; the database keeps the existing `download_limit_kbps` integer (0 = unlimited).
- The stream indicator uses the Material Design `headphones` icon instead of an arrow; its
  tooltip keeps the per-station stream count.
- The speedometer is always visible. Its tooltip always lists the current CPU load per
  core, memory use, the temperature in °C when a sysfs sensor is readable, and whether an
  episode is being converted to MP3. CPU or memory at 90 % or more colours the icon as a
  warning.
- The station list shows a switch instead of the On/Off badge and Switch button; changing
  it saves immediately. The station list and the station detail page refresh themselves
  with a short poll and reload when counts, the last refresh or the switch state change.
  While the edit form has unsaved input, the detail page does not reload.

## Consequences

- Download traffic is sampled for 3 seconds, so the tooltip rate reacts within a few
  seconds and drops to zero during stalls, storage checks and transcoding.
- The temperature is only shown when the container can read `/sys/class/thermal` or
  `/sys/class/hwmon`; others see the same tooltip without temperature.
- The station pages send small status requests in the background; hidden tabs poll less
  often. The existing endpoint `/admin/stations/{id}/status` is complemented by
  `/admin/stations/status` for the list.
- This supersedes ADR 0021.

## Alternatives considered

- **Show values next to the icons** – the top bar is narrow on phones and the operator
  asked for the information in the tooltips.
- **Reload the station page on a timer without a change check** – resets scroll position
  and interrupts reading; comparing a snapshot is nearly as simple.
- **Store the download limit as a floating-point Mbit/s setting** – needs a data migration
  and loses the exact kBit/s value for existing installations; converting at the GUI
  boundary is enough.
