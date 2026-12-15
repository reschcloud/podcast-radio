# 0007 – Warm orange-brown accent colour

- Status: accepted
- Date: 2026-12-15

## Context

The shared design principles (DESIGN.md) name blue as the default accent (`#4d7cf5`
dark, `#3e6ae1` light). The operator prefers a warm orange-brown accent for this app and
asked for it explicitly.

## Decision

- The app deviates from the shared accent token: `--accent` is `#c97a45` in the dark
  theme and `#a85b2a` in the light theme, with matching `--accent-hover` and
  `--on-accent` tokens (`#1a120c` dark text on the dark accent, white on the light accent)
  so links and primary buttons keep sufficient contrast.
- The favicon uses the same accent colour. All other design tokens and principles still
  follow DESIGN.md.
- The design ADR 0005 remains accepted; this ADR records the deliberate colour deviation.

## Consequences

Any future shared-token update that touches `--accent` must keep this app's warm accent
and the contrast values in both themes. A different accent needs a new ADR.
