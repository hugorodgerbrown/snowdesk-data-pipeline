---
name: a-guests-saves-live-on-the-device
description: Guest saving — data:device_saves, window.pwaSavedPlaces, device.py, device_import, claimed_by, pwaForgetAccount (SNOW-1760)
status: current
last-reviewed: 2026-12-27
---

# A guest's saves live on the device

## Decision

A visitor with no account saves places with the same stars, holds and menus
as anyone (Hugo, 27 Dec 2026: signing in adds sync and notifications, not
saving). What they save is on their device and nowhere else.

- **The device holds the rows.** `data:device_saves` in IndexedDB, one row
  per pin, resort, listed place or region. `static/js/device_saves_core.js`
  has the rules, `static/js/device_saves.js` the storage and network.
- **One call for both readers.** Every control that saves, lists or draws a
  saved place calls `window.pwaSavedPlaces`. For an account that is `fetch`,
  the mutation queue and `htmx.ajax`, as before. For a guest the same address
  and body are answered on the device with the status and body the server
  would give, so no control has a guest branch.
- **The server draws a list it does not hold.** With a connection, the device
  posts its rows and `apps/favourites/device.py` turns them into unsaved
  `Favourite` instances, which the account's own builders render: Places, the
  map feed, "Your places", "Your regions" and a pin's sheet. Nothing is
  written and no row is logged. These are reads in all but method, so they
  are `IDEMPOTENCY_EXEMPT_PATHS` and `private, no-store`.
- **With no signal** saving, renaming and removing still work, the map draws
  its pins, and each list is its names and one line saying the rest needs a
  connection.
- **Signing in moves the rows.** Each is stamped with the account
  (`claimed_by`), then posted by itself to `favourites:device_import`, whose
  `Idempotency-Key` is the row's own id. The request names the account the
  page was drawn for, and the server refuses it when another has signed in
  since. It leaves the device once the server
  has it or refuses it for good. A place the account already has is not saved
  twice. A row over the limit is refused and dropped, with the usual message.
- **Signing out takes the account's copies off the device.**
  `window.pwaForgetAccount` (`static/js/forget_account.js`) drops that
  account's cached overlays, panel rows, favourite cards and worker answers.
  Downloaded map areas stay
  ([a-download-carries-its-principal](a-download-carries-its-principal.md)).

Trips, observations, alerts and downloads that follow your content still need
an account: they reach other people, or a phone that is not in your hand.

## Why

**Why not an anonymous account on the server.** It would hold a visitor's
places without their having agreed to anything, need clearing up for ever,
and make "saved on this device only" untrue.

**Why not the mutation queue.** `queue:mutations` is emptied when the account
changes, and signing in is exactly when these rows must still be there.

**Why the server renders a guest's list.** Danger, weather and height come
from the server whoever asks. Building the lists again in JavaScript would be
a second renderer to keep in step with the first, translated strings and all.

**Why rows are claimed before the first is sent.** On a shared phone, a
sign-out half way through must not hand one person's places to the next.

## Consequences

- The browser may delete a guest's places. The first save says so, once per
  device, and a guest's Places list ends with a way to sign in.
- A new kind of saved thing needs a `kind` in `device_saves_core.js` and
  `device.py`, or it is an account's only.
- A new control that writes a favourite calls `window.pwaSavedPlaces`, never
  `fetch` or `pwaMutationQueue` directly.
