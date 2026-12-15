# 0005 – Follow the shared design principles

- Status: accepted
- Date: 2026-12-15

## Context

The reschcloud apps share users. A shared visual language and shared interaction rules
make each app easier to learn and save design work.

## Decision

- The UI follows DESIGN.md of the project template
  (<https://github.com/reschcloud/project-template/blob/main/DESIGN.md>): calm main view,
  one text size, one accent, status colors only for state, Auto/Light/Dark, Material
  Design Icons as the icon set (shipped as inline SVG), no third-party resources, German
  and English.
- Deviations of this app:
  - The player uses the browser's native `<audio controls>` element instead of custom
    play/pause/volume controls; it is wrapped by a status badge and one reconnect loop.
  - No self-signed TLS mode (see ADR 0003); HSTS is only sent when HTTPS is detected.

## Consequences

New UI elements use the existing tokens; a new color needs a token for both themes.
