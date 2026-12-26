# 0029 – Sign-in with the password only

- Status: accepted
- Date: 2026-12-26
- Supersedes: 0011 (GUI credentials in `.env`); the password in `.env` stays as it was

## Context

ADR 0011 asks for a username and a password. There is one operator, so the username adds no
protection and is one more value to type and to configure. In the sibling project pishow, the
password manager Strongbox fills in a sign-in form without a username field on the iPhone. In
other sibling projects it did not, with a password-only form of different markup. How iOS
recognises a sign-in form is not documented; which difference matters is not proven.

## Decision

- **Password only.** `PODCAST_RADIO_ADMIN_PASSWORD` in `.env` is the only credential.
  `PODCAST_RADIO_ADMIN_USER` is removed; a leftover line in `.env` is ignored.
- **The form follows pishow:** `<label for="password">` next to
  `<input id="password" name="password" type="password" autocomplete="current-password">` as
  the first input, and no username field, not even a hidden one. Hidden inputs come after it.
- **Unchanged from ADR 0011:** the password is plain text in `.env`; `setup.sh` generates it
  or asks for it; the app does not start with an empty, default or short (< 12) password
  unless `PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS=true`; it is compared in constant time;
  sessions store a keyed fingerprint, so a new password signs everyone out.

## Consequences

- A custom username stops having an effect. Sessions with the default username `admin` and
  with any other name stay valid until they end.
- AutoFill can only be checked on an iPhone.

## Alternatives considered

- **Keep the username field:** asks for a value without use.
- **Hidden username field:** was in place in a sibling project when AutoFill did not work.
