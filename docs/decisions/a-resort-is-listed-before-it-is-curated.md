---
name: a-resort-is-listed-before-it-is-curated
description: Resort.curated — listed resort is public, fetched once first opened (weather_requested_at); borrowed forecast, status ladder
status: current
last-reviewed: 2026-12-06
---

# A resort is listed before it is curated

SNOW-1510.

## Decision

**`Resort.curated` says whether staff have curated a resort.** It defaults to
True, so every resort before SNOW-1510 is curated and nothing about them
changes. A resort with `curated` False is a *listed* resort: it is on the map,
in search and on its own page, with its pin, its region and its region's
bulletin row, exactly as a curated one is. `Resort.objects.curated()` and
`listed()` split the table.

**Listed is public, not fetched.** `Location.objects.public()` and `named()`
still reach a listed resort's pin and its `ResortLocation` points, so its page
and its points' pages open for anyone. `Location.objects.fetched()` reads a
narrower clause (`_FETCHED` in `apps/locations/models.py`): a resort's pin and
links count only when the resort is curated. So `fetch_weather`, the ingest
weather walk (through `SourceLocation.fetched`), the map's weather layer and
the nearest-forecast candidates all leave a listed resort's points out, as
they leave out a listed place.

**Its forecast is borrowed, and says so.** `build_resort_body` gives a listed
resort a Base point only — its BASE link, else its pin — and no Mid or Top.
With no row of its own the Base reads the nearest fetched point's week through
`apps.weather.services.nearest.nearest_forecast`, and the body names the
lender under the card in the words every borrowing surface uses
(`includes/_forecast_source.html`, anchor `resort`: "Forecast for Mont Fort
(3,329 m), 1.1 km from the resort."). A Base with a row of its own — one a
curated resort also reaches — reads that instead. The pin's own weather page
borrows the same way (`weather_points._borrowed_forecast`).

**The body says how far Snowdesk has got.** A listed resort's body leads with
the place status ladder (`includes/_place_status_ladder.html`): Located is
lit, and Described too once any of lifts, runs, piste km, base or top height,
season opening, website or why it matters is set. Curated resort is the third
step; a curated resort draws no ladder.

**Curating is a flag flip.** The sheet's `curated` column (blank or `true`
curates, `false` lists; `dump_resorts_sheet` writes it last, blank for a
curated resort), the ops tools' `update_resort` and `create_resort`, and the
admin all write it. Nothing else changes when it flips: the next fetch walks
the resort's points, and the body drops the ladder and shows Mid and Top.

**The feed carries it.** `curated` is on the resort wire contract
(`RESORT_FIELDS`), so v1 and v2 carry it. An item or document without it —
from a producer that predates SNOW-1510 — applies as curated
(`contract.RESORT_CURATED`, merged under the loaded fields as `RESORT_LIVE`
is).

## Why

- **A resort is worth finding before anyone has checked its facts.** Adding
  the French, Austrian and Italian resorts one at a time with curated facts
  would leave the map empty outside Switzerland for months. A listed resort
  needs only a name, a pin and a region.
- **A listed resort must not cost a weather request.** Only Snowdesk decides
  where a forecast is fetched
  ([why](snowdesk-decides-where-a-forecast-is-fetched.md)). A hundred-odd
  listed resorts fetched for themselves would grow the Open-Meteo bill for
  points that mostly sit near a fetched one, so they borrow, as a listed place
  does ([the same split](a-place-is-listed-before-it-is-curated.md)).
- **No Mid or Top until curated.** Every point of a listed resort borrows, and
  a borrowed Mid or Top would mostly be the Base's lender again under another
  label, which says more than we know.
- **A flag, not a different model.** A listed resort is a resort in every way
  a reader can see — its page, its URL, its favourites, its search result.
  Curating it must keep all of those, so it is one column on the row rather
  than a place promoted into a new one.

## Consequences

- `places()` is unchanged: a listed place a listed resort pins is no longer a
  place, because a resort reaches it, but it is not fetched either.
- The sheet-integrity tests load all four EAWS fixtures, and so does every
  seed recipe, because the sheet's listed resorts lie outside Switzerland.
- A listed resort's pin is mirrored to the weather service with
  `fetched=False`; curating the resort and re-mirroring sets it True.

## Amendment: weather on demand (SNOW-1628, 6 Dec 2026)

Hugo, 5 Dec 2026: a listed resort should get weather of its own the first
time a reader opens it, and keep it. So "not fetched" now holds only until
then.

- The resort page (`resort_detail`) and the map's resort sheet
  (`resort_sheet_partial`) call `request_resort_weather` with the resort's own
  points (`bulletin_panels.resort_own_points`: the Base the page shows, then
  the pin). Each point not yet asked for is stamped
  `Location.weather_requested_at` by a conditional update, so concurrent first
  views enqueue one fetch.
- `_FETCHED` admits a stamped point that a resort reaches by pin or link, so
  it joins `fetched()` for good: the scheduled `fetch_weather`, the map feed
  and `nearest` all see it. A stamped row no resort reaches stays unfetched.
- `fetch_requested_weather_task` fetches the point at once (the editor's
  `prime_location` path) and drops today's map-feed memo. That first view
  still shows the borrowed forecast.
- A sheet warmed for a downloaded area carries `X-Snowdesk-Warm` and asks for
  nothing: a download is not a reader opening the resort.
- Permanent by choice (Hugo, 5 Dec 2026): no expiry for a resort nobody opens
  again. A crawler's visit counts; at most every listed resort switches on.
