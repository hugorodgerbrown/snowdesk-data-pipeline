---
name: powder-alerts-ride-the-bulletin-run
description: Why the powder alert (new snow imminent, SNOW-1575) is evaluated inside send_bulletin_alerts — SnowOutlook history per fetch, PowderAlert events by onset, PowderSendDay one a day, the snow clause in the bulletin push
status: current
last-reviewed: 2026-11-27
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
- **One a day, claimed first.** `PowderSendDay`, unique on account and
  Alpine date, is created before any powder row is claimed. Two
  overlapping runs that found different places cannot both send: the one
  that loses the insert claims no powder row, and its message is re-worded
  without the snow. A day whose message reached nobody may be claimed
  again later that day.
- **The places.** Resorts and region pins at their region's centroid;
  dropped pins with their switch on (`FavouriteQuerySet.powder_pins`) at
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
- Gating costs one more query when no outlook is new.
