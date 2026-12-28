---
name: a-guests-saves-live-on-the-device
description: Guest saving — data:device_saves, data:device_routes, pwaSavedPlaces, pwaSavedRoutes, device_import (SNOW-1760 to 1762)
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

### Routes (SNOW-1761)

An SAC tour and a drawn line are kept the same way, in `data:device_routes`,
behind `window.pwaSavedRoutes` (`static/js/device_routes.js`, rules in
`device_routes_core.js`). `static/js/device_store.js` holds what both share:
one write at a time, the claim and the move.

- **A row holds what the route was made from and the Feature the server
  drew**: the tour's uuid or the line's points, then the geometry, profile and
  slope. So a saved route opens with no signal, and the map and the list need
  no request. This is the difference from places, whose danger and weather
  change daily; a line's terrain does not.
- **A row described by an older build is described again**, a few at a time,
  as is a line drawn with no signal.
- **Moving a route in makes it again on the server** from the uuid or the
  points (`routes:device_import`). The Feature the device holds is never
  trusted, and the reader's name for it is kept.
- A guest's own rows and a followed link's route are drawn together.
  `data-routes-eligible` says only whether the server has a list to read.
- Sharing a line and planning a trip go to sign-in.

### GPX files (SNOW-1762)

A file, or a route carried over from the GPX Explorer, is a third kind of row
in the same store. `routes:device_file` reads it, answers and keeps nothing.

- **The row holds the server's own reading, not the file.** `track` is the
  parsed route, compressed and signed
  (`apps/routes/services/device_tracks.py`). Signing in hands it back, and
  the server accepts only what it signed. It carries a version, because a
  device may hold one for months.
- **A file with times is a route until sign-in, then that day's trip.** Trips
  are an account's. The save message names the day.
- **One file gives one row and one route or trip.** The track has no
  timestamp in it, so the device can tell it holds that file already, and the
  account's own copy is looked for under the user's lock.
- **A track over 100 km is drawn from its own heights** until it is in an
  account: a request with no account samples no further.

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

**Why the reading and not the file.** A file can be 5 MB and the device may
hold 25. The GPX Explorer has no file left to give. A GPX written again from
the thinned line would lose the pauses, so the trip would show the wrong
moving time.

**Why it is signed.** The track is written to an account without being parsed
again, so the server must know it wrote it.

## Consequences

- The browser may delete a guest's saves. Help says so. The first save, a
  place or a route, says where it is kept and that signing in retains it, once
  per device. The Places and Routes lists end with the same words and a way to
  sign in. The browser and the installed app have a sentence each (SNOW-1767;
  shortened by Hugo, 28 Dec 2026: the warning about deletion was too long for
  a message).
- **Installing on an iPhone leaves them behind.** A Home Screen app does not
  share Safari's storage ([WebKit bug 181849](https://bugs.webkit.org/show_bug.cgi?id=181849)).
  Signing in first is what takes them along, so the install card and Help say
  so. Not yet confirmed on a real iPhone.
- A new kind of saved thing needs a `kind` in `device_saves_core.js` and
  `device.py`, or it is an account's only.
- A new control that writes a favourite calls `window.pwaSavedPlaces`, never
  `fetch` or `pwaMutationQueue` directly; one that writes a route calls
  `window.pwaSavedRoutes`.
