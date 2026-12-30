---
name: the-today-card-opens-from-memory
description: Why the Today card opens from memory and checks behind it (today_panel.js kept answers, warm ask; no service-worker cache, no ETag)
status: historical
last-reviewed: 2026-12-30
---

# The Today card opens from memory

> **Removed with the Today card by SNOW-1779.** Avalanche lists the reader's regions, and the Today page has the cards. `today_panel.js` is gone.

The map's Today card (`static/js/today_panel.js`, `/partials/today/`)
opened empty, waited about a second for the server, then filled. The cards
only change when a new bulletin lands, so that wait bought nothing (Hugo,
1 Dec 2026).

## Decision

- **Keep the last answer for each day, in the page.** The module keeps
  the last fragment it got for each `?d` (the alert's day under `""`).
  An open shows it at once and asks the server again behind it.
- **Swap only a changed answer.** The check's HTML is compared with what is
  in the card. The same answer touches nothing, so nothing flashes and the
  reader keeps their scroll. A different one is swapped in place. A failed
  check leaves the kept cards up instead of an error.
- **A kept answer is for one calendar day.** Each answer records the
  device's day it was fetched on. When the device's day has moved on, every
  kept answer is dropped, so a map left open overnight never shows
  yesterday's cards as today's. A change to the Saved list
  (`snowdesk:favourites-changed`, `snowdesk:favourited-resorts-changed`)
  drops them too.
- **A signed-in map asks once, ahead.** Two seconds after the map loads,
  a signed-in page (the `pwa-user-id` meta) asks for the alert's day, so
  the first open is instant as well. An open while that ask is under way
  waits for it instead of asking again. A visitor's card is the sign-in
  prompt and is asked for on open, as before.

## Why not

- **The service worker's cache.** The worker can answer a request from its
  cache, but it cannot tell the page that a newer answer has arrived. The
  page needs that signal to swap the cards. The fragment is also
  `no-store`, since it holds the reader's own places, so the worker passes
  it through.
- **ETag and 304.** Working out whether anything changed costs the same
  bulletin lookups as rendering the cards, and the trend line ("down from
  2+") is computed per request (`apps/public/today_body.py`), so a 304
  would save bytes, not the second.
- **Keeping it on the device across launches.** That would also make a
  cold launch instant, but it stores a reader's places on the device and
  needs its own ticket. Memory goes with the page, and a sign-out loads a
  new page.
