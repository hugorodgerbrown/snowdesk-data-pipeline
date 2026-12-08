---
name: powder-alerts-ride-the-bulletin-run
description: Why powder alerts (SNOW-1575) run inside send_bulletin_alerts — SnowOutlook per fetch, PowderAlert events by onset, PowderSendDay one a day
status: current
last-reviewed: 2026-12-08
---

# Powder alerts ride the bulletin run

**Decision (SNOW-1575, Hugo 2026-11-27).** When at least 20 cm of snow is
forecast in the next 48 hours at a place someone has saved, with the snow
starting within a day, they get a push. It is not a second job: the
hourly `send_bulletin_alerts` run evaluates it inside `evaluate_account`,
so it shares the night hold, the gate, the claim/`PENDING` delivery and
the one message per person per run. A run with a bulletin alert carries
the snow as one clause of that push; a run without one sends the snow
alone. It replaces SNOW-944, which put forecast snow inside the bulletin
alert and was cut.

## The pieces

- **A history of outlooks.** `Weather` is one row per location and day,
  refined in place, so "two forecast updates in a row agree" had nothing
  to compare. `SnowOutlook` keeps one row per location per live fetch:
  the snowfall summed over `[fetched_at, fetched_at + 48 h)` from the
  hourly series of today, +1 and +2, and the first hour of 0.5 cm or more.
  `record_outlook` writes it at the end of `fetch_station_task`, in the
  fetch's transaction, and prunes the location's outlooks older than 72
  hours (`OUTLOOK_RETENTION`).
- **An event is its onset.** `PowderAlert` is one row per account,
  forecast point and event. A qualifying forecast belongs to the open
  event whose logged onset is within 24 hours of its own; an event closes
  48 hours after its logged onset. It sends again only when the total
  grows by half on the last told, or the snow is due six or more hours
  earlier. A forecast that shrinks or collapses does not qualify, so it
  neither sends nor opens an event; when it comes back it matches the
  still-open event and goes through the re-send rules.
- **A storm is one event, however long it falls.** While snow is falling,
  each fetch's onset is its own first hour, so the onset slides forward
  with every update; matched by the 24-hour window alone, a storm a day
  old would read as a new event and push again. So an outlook whose snow
  is already falling (its onset at or before the run, or within the first
  hour after its fetch) and no event within 24 hours continues the latest
  open event that has already begun, whatever the gap, and **never opens
  an event**: snow that is falling is no longer about to fall. An event
  within 24 hours still matches first, so snow that arrives early re-sends
  as earlier rather than going untold. An event keeps its first onset, moved
  only earlier on a re-send, and still closes 48 hours after it. The close
  is not extended for a storm that goes on: once it has closed, the
  falling snow finds no event and, opening none, sends nothing, so day 3
  of a four-day storm is not re-alerted. A later snowfall, forecast to
  start more than 24 hours from the logged onset while it is still to
  come, opens a new event; so does a new storm after a dry spell. One
  cost: someone who turns alerts on mid-storm is not told about it.
- **One a day, claimed first.** `PowderSendDay`, unique on account and
  Alpine date, is created before any powder row is claimed. Two
  overlapping runs that found different places cannot both send: the one
  that loses the insert claims no powder row, and its message is re-worded
  without the snow. A claimed day under which every place was lost is
  deleted, so it holds no other run off. A day whose message reached nobody may be claimed
  again later that day.
- **The places.** A saved resort at its own point: its Mid-mountain
  link, else Top, else Base, else its pin (`Resort.location`), among the
  fetched points (SNOW-1638, Hugo 2026-12-08: a region's centre can be
  kilometres from the resort and at any height; "Base or not, it's the
  right place at least"). A listed resort someone gets alerts for has its
  own points requested once by the same run
  (`request_saved_resort_weather`, through SNOW-1628's
  `request_resort_weather`), so it need not wait for a reader to open it.
  A resort with no point of its own, and every region pin, at the region's
  centroid; dropped pins with their switch on (`FavouriteQuerySet.powder_pins`) at
  the forecast point they borrow; a saved trip's regions, today and
  tomorrow, at each region's centroid. A pin outside every region still
  qualifies and names no danger.
- **The words.** Alone: "New snow at Verbier" / "35 cm by Saturday.
  Danger rising to 3." The danger compares the snow day's main level with
  today's ("rising", "stays", "easing"; the sub-level alone is "stays"),
  or gives today's while the snow day is unpublished ("Danger today: 2").
  Joined to a bulletin alert, it is a short clause ahead of the places,
  "35 cm at Verbier by Saturday · Verbier · SLF, 17:00", and the danger is
  the bulletin's to tell. The clause sits before the provider so the
  phone's rewrite of the release time (`_pushBody`, which keeps
  `body_lead`) keeps it. The payload's `level` is the snow day's danger,
  or today's, so the alert icon shows (SNOW-1576).

## Why in the bulletin run

- **One message, one hold, one gate.** A separate job would need its own
  night hold, its own claim and its own bundling, and could still send two
  pushes in one hour. Inside `evaluate_account` the snow is one more thing
  the message says.
- **The ingest boundary holds.** As with bulletins
  ([why](the-alert-run-is-gated-on-change.md)), the weather fetch does not
  call into alerting: it writes an outlook, and the gate reads new
  outlooks (`_powder_accounts`) as one more reason to evaluate an account.
- **Staging stays quiet.** The data feed (`apply_weather`) writes no
  outlooks, so an instance fed by it never opens the gate for snow and
  never sends a powder alert.

## Consequences

- A powder-only message has its own push topic, `snow-<YYYYMMDD>`, so it
  never replaces a waiting bulletin alert, and is held until the snow
  starts.
- `recent_alerts` lists each sent powder place as its own entry, with its
  snow line and a link to the place (its forecast page, or the trip page).
- With no channel at all (no device, email off) nothing is written for
  the snow, so it is still untold when a channel appears.
- The gate opens only for an outlook over the bar (`total_48h_cm` of
  20 cm or more) fetched since the last run, read by the indexed
  `fetched_at`: every fetch writes an outlook, and the rest cannot make a
  place qualify. It costs one more query when none is new.
- `evaluate_powder` reads every place's outlooks, the account's open
  events and the danger levels in one query each, however many places.
