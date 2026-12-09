---
name: suunto-tokens-are-stored-encrypted-in-their-own-app
description: Send to Suunto — apps/suunto, SuuntoConnection Fernet-encrypted tokens, SuuntoClient, send_route on the request path, suunto_route_sync
status: current
last-reviewed: 2026-12-09
---

# Suunto tokens are stored encrypted, in an app of their own

## Decision

Sending a route to a Suunto watch (SNOW-1535) lives in **`apps/suunto`**, a
small app of its own, and the OAuth tokens Suunto issues each reader are
**stored encrypted** in `SuuntoConnection`, one row per user.

- `apps/suunto/crypto.py` encrypts with Fernet (`cryptography`, already a
  dependency). The key is the URL-safe base64 of the SHA-256 of
  `SUUNTO_TOKEN_ENCRYPTION_KEY`, so the setting can be any long random
  string. It must be generated (Render's Generate, or
  `openssl rand -base64 48`), never a passphrase: SHA-256 is a fine
  derivation only for a high-entropy input. It is read when used: an environment without it runs until
  something encrypts, then raises `ImproperlyConfigured`.
- `SuuntoConnection` stores `access_token_encrypted` and
  `refresh_token_encrypted`; code reads and writes them only through the
  `access_token` and `refresh_token` properties. The admin shows neither
  column, and no log line carries a token.
- `SuuntoClient` (`apps/suunto/client.py`) is plain `requests` with a
  module-level timeout, as `apps/data_feed/client.py` is. It raises
  `SuuntoAuthExpired` for a 401 (and for a refused refresh grant) and
  `SuuntoError` for everything else.
- `send_route` (`apps/suunto/services.py`) uploads the same document
  Download GPX gives (`build_gpx`) and refreshes at most once per send:
  when the token has expired, or else on a 401, then retries once. The
  refresh holds the row with `select_for_update`, and a send that finds the
  stored refresh token already replaced uses the new tokens, so two
  concurrent sends never spend a rotated refresh token twice. When Suunto refuses the refresh
  token, or a stored token cannot be decrypted, the connection is deleted
  so the reader is asked to connect again. Any other failure keeps it.
- The send runs **on the request path**. It is one small upload the reader
  waits on; the timeout is short and the view is rate-limited. Invariant 3
  covers subscription email only.
- Everything sits behind the `suunto_route_sync` waffle flag; every
  `/suunto/` view answers 404 outside it.

## Why

**Why encrypt.** A Suunto access token lets its holder write to somebody
else's Suunto account, and the refresh token renews that indefinitely. A
database dump, a staging copy (`bin/sync-staging-data`) or a backup should
not carry working credentials for third-party accounts. Our own passwords
are hashed and our own OAuth server (`apps/oauth`, mcp-auth) stores tokens
it issues itself, which it can revoke; these are tokens issued TO us, which
only Suunto can revoke. Nothing in the codebase stored such a thing before,
so there was no encrypted-field pattern to follow, and a field library
would be a dependency for two columns.

**Why a key of our own, derived.** Reusing `SECRET_KEY` would tie the
tokens to the session-signing key: rotating that after a leak would
silently orphan every Suunto connection. A separate setting can be rotated
on its own schedule. Rotating it orphans the stored tokens; a send then
finds them unreadable, deletes the connection and asks the reader to
connect again, which is the right outcome rather than an error.

**Why its own app.** `apps/oauth` is Snowdesk acting as an OAuth
*provider*; this is Snowdesk as a *client* of a third party, with its own
model, credentials, network hosts and failure modes. Putting it in
`apps/routes` would make the routes app own a third party's credentials,
and `apps/accounts` is about the account itself. A watch brand is a unit
that could be switched off or removed whole. `apps.routes` imports two
things from it — `has_connection` and `suunto_enabled` — to draw the menu
item; `apps.suunto` reads routes through `Route.objects.for_user` and
`build_gpx`. It imports nothing from `apps.ingest`.

**Why synchronous.** The django-tasks route (`.enqueue()` and a later
toast) would need a way to tell the reader the outcome after the response,
which the map has no channel for, and production's worker queue would add
seconds to a call that takes well under one. If Suunto's import turns out
to be asynchronous, or slow in practice, revisit this.

## Consequences

- A new environment needs `SUUNTO_CLIENT_ID`, `SUUNTO_CLIENT_SECRET`,
  `SUUNTO_SUBSCRIPTION_KEY` and `SUUNTO_TOKEN_ENCRYPTION_KEY`, plus the
  callback (`/suunto/callback/`) registered as a redirect URI in Suunto's
  partner programme, before the flag is opened.
- Sending the same route twice gives the reader two copies in Suunto:
  `/v2/route/import` always creates. Replacing a copy would need its `oid`
  stored and the export, edit and PUT round trip.
- Losing `SUUNTO_TOKEN_ENCRYPTION_KEY` costs every reader one reconnect,
  nothing more.
