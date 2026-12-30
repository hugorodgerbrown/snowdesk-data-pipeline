---
name: alerts
description: Bulletin and powder alerts — send_bulletin_alerts, BulletinAlert, PowderAlert, SnowOutlook, notify_when, trip_places, /today/, today_target
status: current
last-reviewed: 2026-12-06
---

# Bulletin alerts

One message per country per person per run, naming every place in that
country whose bulletin is new or has changed (SNOW-1622,
[why](decisions/a-bulletin-alert-is-about-one-country.md)). Push first; email when no device can show a notification,
or always if the person asks. Phase A of the roadmap (SNOW-937).

**Going public (SNOW-1361).** The settings, the region alerts switch and the
since strip stay behind the `bulletin_alerts` flag, which is widened in the
admin rather than in code. The scheduled sender is behind the
`schedule_send_bulletin_alerts` switch. "Going public" records the order.

## The pieces

| Step | What | Code |
|------|------|------|
| State | What a reader would notice in a bulletin: level, subdivision, problems with aspects, elevation band and rating. Version-stamped JSON and a 16-char fingerprint, computed once by the service and stored in the render model's `derived.state` (SNOW-1341) | `apps/ingest/normalise/bulletin_state.py` — `BulletinState`, `bulletin_state`; `state_of` (the stored state, `apps.ingest.public`); `apps/bulletins/services/bulletin_change.py` re-exports them and holds `summarise_change` |
| Decision | Whether a (place, day) sends, is skipped, or is recorded silently | `apps/bulletins/services/alerts.py` — `decide` (pure) |
| Words | One title and body for every alert: which country's bulletin, for which day, where and when it was released | `apps/bulletins/services/alert_wording.py` — `alert_message` |
| Run | Per account: evaluate every place, one message per country (`CountryMessage`), deliver, log | `alerts.evaluate_account`, `alerts.deliver`; `send_bulletin_alerts` |
| Log | One `BulletinAlert` row per (account, region, day, state). The previous row is the "last told" state, so the log *is* the change memory | `apps/bulletins/models.py::BulletinAlert` |
| Email | Sent from `ALERTS_FROM_EMAIL` via a django-tasks worker, with one-click `List-Unsubscribe` and a fresh `X-Entity-Ref-ID` (SNOW-1552); Reply-To is `ALERTS_REPLY_TO_EMAIL` when set (the feedback inbox), and the footer links `/feedback/` (SNOW-1503) | `apps/accounts/services/alert_email.py` |
| Landing | Every alert lands on the Today page, `/today/`: a section per country (SNOW-1621), released ones first and the rest "not yet available", holding a card per place, A–Z, with the detail; tomorrow once any followed place has it (SNOW-1497). `/today/<day>/` takes that day as today; `/alerts/<day>/` redirects there. A tapped alert with the app open on the map opens the Avalanche panel there (SNOW-1751) | `apps/public/alert_views.py` (`today`, `today_sheet_partial`, `alerts_day`), `apps/public/today_body.py`, `alerts.today_target`, `public/today.html`, `public/partials/_today_body.html`, `static/js/sw.js` (`notificationclick`) |
| Since strip | A ledger at the top of the region body (Hugo, 2026-11-18): "Since Friday", the direction (▲ ▼ ▸◂) and both days' danger tiles, always both; then one row per problem that came, changed or went, tagged "New", "Conditions changed" (one constant-width tag whatever moved, SNOW-1530) or "Gone". It points at the bulletin below and leaves aspects, elevations and levels in words to it. The tiles read the render model, so SLF's neutral "=" shows as it does on the problem cards, while the state folds it into no sub-rating for the comparison | `templates/includes/_since_strip.html`, `public.bulletin_panels._since_strip` (`_since_rows`, `_since_direction`, `_since_tile`) |
| Region switch | "Alerts for this region" at the foot of every region's bulletin, signed in (SNOW-1498): on when a place in the region has alerts on; on switches them on or pins the region, off switches them off and deletes nothing. Never touches `notify_when` | `favourites.services.set_region_alerts`, `region_alert_switch`; `favourites:region_alerts`; `public/partials/_region_alerts_switch.html` |
| Settings | Mode, email, this device, and a switch per place | `apps/accounts/alert_views.py`, `_alert_settings.html`, `alerts_optin.js` |
| Dot | The Avalanche tab shows a red dot (per device) while the newest message of the past week is one this device has not seen: it goes when the Avalanche panel or the Today page opens. Read on the map only, for an account with alerts on. The bell that listed the messages was retired by SNOW-1366, and the Today sun by SNOW-1779 | `alerts.recent_alerts`, `accounts:alert_recent` (`/account/alerts/recent/`), `alert_views.alert_list_url` (`data-alerts-url` on `_phone_tabbar.html`), `static/js/phone_tabs.js`, `static/js/today_seen.js` (`window.pwaTodaySeen`) |
| Replay | A real season's alerts for one region, in delivery order | `services/replay.py`, `replay_bulletin_alerts`, staff `/_alerts-replay/` |
| Powder (SNOW-1575) | New snow about to fall at a saved place: the outlook per fetch, the places, the event log, the one-a-day claim and the words | `apps/weather/services/snow_outlook.py` (`SnowOutlook`, `record_outlook`); `alerts.powder_places`, `evaluate_powder`, `_claim_send_day`, `_claim_powder`; `PowderAlert`, `PowderSendDay`; `alert_wording.SnowAlert`, `snow_line`, `danger_phrase`, `snow_message` |

## Rules

- **The region switch (SNOW-1498).** Every region's bulletin, on its page
  and in the map's region sheet (above "Highlight problem terrain"), ends with
  an "Alerts for this region" switch for a signed-in reader while the
  `bulletin_alerts` flag is on. It is on when a region pin on the region,
  or a saved resort in it, has `Favourite.alerts` on. Turning it on flips
  those places on, or, with none, pins the region with its alerts on, and
  the response's `HX-Trigger: region-pin-changed` makes the map's star
  fill. Turning it off flips them off and never deletes a place. It never
  changes `Account.notify_when`: while that is off, a line under the
  switch says so and links to settings. The page and the sheet are cached
  (the page by its bulletin's ETag; the sheet in memory, in the browser
  and offline), so they carry only a slot that GETs the switch, `no-store`,
  on load. It replaced SNOW-1325's one-line prompt.

- **Off until chosen.** `Account.notify_when` defaults to `OFF`. Email is
  the fallback, so a default of on would email people who never asked.
  Turning alerts on stamps `alerts_enabled_at`; a day already under way
  then is recorded as `BASELINE` rather than announced.
- **Which places.** Region pins and saved resorts, each with
  `Favourite.alerts` (default on). A dropped pin never alerts. Places in
  one region are one place and one send-log row; on the Today page each
  name is its own card. The Today page lists every region pin and saved
  resort, switch on or off (`account_places(alerts_only=False)`).
- **Saved trips (SNOW-947, SNOW-945).** A trip the account has saved
  (organiser or not, `Trip.objects.for_user`) is a place on its own day
  only, covering every region its route crosses — `track_regions`, the
  rule the trip page and the Plan page use, so the alert covers what the
  trip page shows. `trip_places` builds them and `places_on` folds them
  into the day's pins. A trip that stays in one region is a place in that
  region, and in a pinned region it is one place and one row, with both
  names. A trip crossing several regions is one place of its own
  (`AlertPlace.regions`, keyed by the trip page): it writes one send-log
  row per region and fires when any of them does. On the Today page it
  is a card per region, each opening the trip page. A track outside every region
  adds nothing. Trips follow the account's alert setting; there is no
  per-trip switch
  ([why](decisions/a-route-carries-the-regions-it-crosses.md)).
- **Which bulletin.** `RegionDayRating.source_bulletin` — the same issue
  the map shows for that day.
- **Modes.** `NEW_BULLETIN` restates the establishing issue every day;
  `CHANGES` sends only when the level moved or a problem came or went
  from the day before — except
  on a saved trip's day, whose establishing issue always sends (Hugo,
  2026-10-30: the night before you go, you want the bulletin). A pin's
  quiet day logged `SKIPPED` before the trip was saved does not count as
  the trip's alert. An update
  to a day already told (a morning or unscheduled reissue) sends in
  `NEW_BULLETIN` whenever it reads differently from what was last told,
  and in `CHANGES` only when the level moved or a problem came or went
  (Hugo, 2026-11-16, after SLF's unscheduled morning update went untold).
  A reissue a reader could not tell apart (same fingerprint) never sends,
  and neither does one whose logged state can no longer be read.
- **One message per country (Hugo, 2026-12-03, SNOW-1622).** A run
  groups the places that send by their region's country
  (`alerts.country_of`, from `MajorRegion.country`) and sends each
  country its own push and email, as its bulletin lands: Switzerland
  (SLF), France (Météo-France), Austria and Italy (ALBINA), the last two
  apart even when ALBINA releases them together. Countries go in release
  order, then by code (`_by_country`). A trip crossing a border is named
  in each country's message, with that country's regions. Each message is
  claimed and queued on its own, so another run holding one country's
  rows re-words only that country's message. Four pushes on a busy
  evening are fine (Hugo): there is no bundling across countries.
- **The push names the country, the day and the places (SNOW-1550,
  SNOW-1622).** The title is "Switzerland · Monday's bulletin", by the
  earliest day any place in the message is for. The body names two
  places, then "+N more", then when the bulletin was released:
  "Verbier, Val d'Hérens +3 more. Released 17:00."
  (`alert_wording.push_copy`). The provider is not named. Places are
  named in `place_order`: a saved trip's day first, then the highest
  danger, then A–Z. The time is named only for one release instant; at
  several the body ends with the places. The server writes the time in
  Europe/Zurich and sends the instant as `issued_at` with
  `body_template`, the body with a `{time}` slot; the service worker
  (`_pushBody`) fills the slot in the phone's own zone, 24-hour. A
  service worker from before SNOW-1622 finds no `body_lead` and shows the
  server's body. A reissue reads the same with its own time. The danger
  level stays off the push.
- **The email names the day and every place (SNOW-1552).** The subject
  is "Switzerland · Monday's bulletin: Verbier, Val d'Hérens", two places then
  "+N more" in `place_order` (`alert_wording.email_subject`). A hidden
  preheader writes the inbox preview, led by the first place in that
  order: "Considerable (3) in Verbier, up from Moderate. SLF released it
  at 16:00 GMT." (`email_preheader`). The email opens with the Snowdesk mark
  and name, the title and "Released by SLF at 16:00 GMT", then one row per place (`email_rows`): a tile in the EAWS
  colour holding the level's figure, "2" or "2−" (`CHIP_COLOURS` in
  `alert_email.py`), then the place, its lead problem with where it is,
  and its move (`trend`) only when it moved: a held level says nothing, so
  the problem has the row's full width in a phone mail client. The lead problem is
  the first the stored bulletin lists (`lead_problem_type`, read from the
  render model, since `BulletinState` sorts its problems by type). A trip
  crossing several regions is one place in the subject but a row per
  region that fired, "Haute Route · Arolla", each with its own tile
  (`PlaceAlert.regions`), and it is ordered by its most dangerous region. The button "See Monday's bulletins" opens `/today/`;
  the footer keeps "Change what you get", "Stop alert emails" and "Tell
  me what you think".
- **The email's clock (Hugo, 2026-12-06).** The release time is one
  time with its zone's abbreviation, in the account's zone
  (`account_zone`, SNOW-1551): "16:00 GMT", "17:00 CET", "17:00 CEST",
  "11:00 EST", and the Alps' ("17:00 CET") while the account has no zone
  saved. "Your time" and "in the Alps" read as unclear and are gone. With several providers, or one at several times, it names
  who and not when, as the push does.
- **One email per issue.** Every alert email carries a fresh
  `X-Entity-Ref-ID`, and the subject carries the day and places, so Gmail
  never threads two issues into one conversation. Before SNOW-1552 every
  email had the subject "New avalanche bulletin" and Gmail folded each
  new one behind "Show quoted text". A delivery task queued before
  SNOW-1552 carries no rows and still sends that earlier email.
- **No places in command output.** `send_bulletin_alerts` prints each
  message's title, never its body, because the body names a person's
  places and the output lands in the command register. Each account is
  labelled by its pk and mode, never its email address (SNOW-1622).
- **The landing page.** Every alert opens the Today page, `/today/`
  (SNOW-1497; `/alerts/<latest day>/` before it), which applies the alert's
  own rule — the next day once any followed place has its bulletin — and
  holds the detail and is not clever: one card per name the person
  follows a place by, A–Z, nothing merged or summarised. The cards sit in
  a section per country (SNOW-1621, `TodaySection`): its name, then who
  released its bulletin and when, in the reader's zone ("SLF · released
  16:00"), or "not yet available" while none of its cards has the day's
  bulletin. One card out releases the country; the others keep "isn't out
  yet". Released countries come first in release order, waiting ones A–Z
  after; Austria and Italy are apart though ALBINA releases both. Cards
  fold by the total across every section. An alert still opens the page at
  the top. A card shows the
  danger tile, the level and its move since the day before
  (`alert_wording.trend`: "up from Moderate", "up from 2−"; nothing when
  it held),
  each problem with its aspect rose and band as the bulletin page lists it
  (`problem_cards_for_bulletin`, so a split day keeps each period apart),
  the forecast new snow
  ("20 cm new snow forecast." at 5 cm or more, `alerts.forecast_new_snow`
  and `NEW_SNOW_MIN_CM`, SNOW-944), the provider with its release and
  validity times, and links to the map (or that name's own trip,
  `AlertPlace.label_urls`) and the provider's PDF. A trip crossing several regions is a card per region. The since
  strip reads `change_sentences`' level sentence as its screen-reader summary. A season start
  or a restart inside the season (`had_bulletin_in_season`,
  `SEASON_GAP_DAYS`) is still decided and logged, but no longer worded.
- **One day per place.** If today and tomorrow both fire for one place,
  tomorrow is the message and today is logged `SKIPPED`.
- **Night hold.** 22:00–06:30 Europe/Zurich nothing is sent; the 06:30
  run picks up what was held. A held run tallies `held`.
- **Gate (SNOW-1491).** A run looks back to the start of the last
  committed run that evaluated (`last_evaluated_at`; held, gated, dry,
  failed and partial runs never count) and evaluates only the accounts
  `accounts_to_evaluate` names since then, less a 15-minute overlap. Four
  things reopen an account: a bulletin changed in a region one of its
  places covers (a `Bulletin` linked to the region written since, which
  survives a deleted `RegionDayRating`, or a rating for today or tomorrow
  written since, or a day the last run did not look at); an undelivered
  alert for today or tomorrow (`FAILED`, or `PENDING` past
  `STALE_PENDING`); a favourite saved or changed, a trip joined, or a
  trip it is on edited; alerts turned on (`alerts_enabled_at`, never a
  profile save). With none the run prints "Nothing changed since …:
  skipped." and tallies `gated`. With no evaluating run yet, or
  `--full`, every alerting account is evaluated
  ([why](decisions/the-alert-run-is-gated-on-change.md)).
- **Reach.** `deliver` writes the rows `PENDING` and queues one worker
  (`_worker_deliver_alert`). It pushes to every active `PushSubscription`
  first, then emails from what actually happened: `ALWAYS` emails anyway,
  `FALLBACK` emails when no push was trusted (no device, every one
  refused — an expired device's 410 included — or every device that took
  one still owes a receipt for its last alert, SNOW-1494: see
  [`push-notifications.md`](push-notifications.md#delivery-receipts-and-retirement)),
  `NEVER` never does, and
  never to an unverified account. The rows become `SENT`, or `FAILED` when
  nothing reached the person. A `FAILED` row is not counted as told, so the
  next run sends again. With no possible channel at all the rows are
  logged `SKIPPED`, so the state still advances.
- **Urgency and lifetime** (SNOW-1495). Each push's `Urgency`, TTL and
  `Topic` follow what the alert says: see
  [`push-notifications.md`](push-notifications.md#urgency-ttl-and-topic).
- **Retry and overlap** (SNOW-1362). A device or the mail server raising
  counts as that channel failing, and a crashed worker still settles its
  rows from what had gone. A `PENDING` row older than `STALE_PENDING`
  (30 minutes) is no longer counted as told, so a lost worker's alert is
  sent again; one a run holds fresh `PENDING` is not claimed by another,
  so two overlapping runs send it once, and a partly claimed bundle sends
  only the places this run won.

## Powder alerts (SNOW-1575)

A push when a real snowfall is about to hit a saved place
([why it rides the bulletin run](decisions/powder-alerts-ride-the-bulletin-run.md)).

- **The bar.** 20 cm or more in the next 48 hours (`POWDER_MIN_CM`), the
  snow starting within 24 hours of the run (`POWDER_ONSET_WITHIN`), in the
  location's two latest `SnowOutlook` rows both. The total told is the
  lower of the two. One bar for everyone; it follows `notify_when` (not
  Off) and has no switch of its own.
- **The outlook.** Each live fetch (`fetch_station_task`) writes one
  `SnowOutlook` per location: the hourly snowfall summed over
  `[fetched_at, fetched_at + 48 h)`, null hours as none (all null: no
  total), and the first hour of 0.5 cm or more as the onset. Kept 72
  hours. The data feed writes none, so staging sends no powder alerts.
- **Which places.** Region pins and saved resorts at their region's
  centroid; dropped pins with `Favourite.alerts` on
  (`FavouriteQuerySet.powder_pins`) at the forecast point they borrow,
  in a region or not; a saved trip of today or tomorrow at the centroid
  of every region it crosses, whether or not those are pinned. Places at
  one point are one, with every name.
- **Events.** One `PowderAlert` per account, point and event. A forecast
  belongs to the open event whose logged onset is within 24 hours of its
  own; an event closes 48 hours after its onset. It sends once, and again
  only when the total grows by half or the onset comes six or more hours
  earlier. A shrinking or collapsed forecast sends nothing; a `FAILED`
  row is sent again. Snow already falling (onset at or before the run, or
  within an hour of its fetch) with no event within 24 hours continues the
  latest open event that has begun, and never opens one, so a long storm, whose onset slides forward
  with each fetch, is one push; an event keeps its first onset and closes
  48 hours after it, not extended
  ([why](decisions/powder-alerts-ride-the-bulletin-run.md)).
- **One a day.** `PowderSendDay` (unique on account and Alpine date) is
  claimed before any powder row, so two overlapping runs send one powder
  message. Once it is delivered nothing more goes that day; a day that
  reached nobody may be claimed again.
- **The words.** Alone: "New snow at Verbier" / "35 cm by Saturday.
  Danger rising to 3.", opening that point's forecast (or the trip page).
  The snow day is the onset's day, or tomorrow when the snow starts
  today. The danger compares the snow day's main level with today's:
  "Danger rising to N", "Danger stays at N" (a sub-level move alone stays)
  or "Danger easing to N"; with no bulletin for the snow day yet, "Danger
  today: N"; nothing for a pin outside every region. Several places:
  "New snow at Arolla, Verbier +1 more" / "Up to 41 cm by Saturday.",
  opening `/today/`. With a bulletin alert in the same run, one push:
  "35 cm at Verbier by Saturday · Verbier. Released 17:00.", the snow
  riding the run's first country message only. The payload's
  `level` is the snow day's danger, or today's.
- **Email** follows `alert_email` as every alert does: a "New snow" line
  per place, led by the same level tile as a place's row (the payload's
  `level`, "–" with none), under the bulletin rows, or a powder-only email whose button
  reads "See the forecast".
- **Delivery.** Urgency `normal`, `high` on a trip's day; held until the
  snow starts; a powder-only push takes the topic `snow-<YYYYMMDD>`.
- **Gate.** A new outlook over 20 cm (by `fetched_at`) at a point any of an account's powder places is
  read at, or a powder row still undelivered for an open event, reopens
  the gate (`_powder_accounts`).
- **Listed** by `recent_alerts`, one entry per place sent, with its line
  and link. The command tallies `powder_messages`.

## Resending an alert

`resend_bulletin_alert --email <address> --commit` sends an account's last
delivered message again, by its own channels or by `--channel`, without
touching the send log (SNOW-1493). It sends today's wording, not the text
stored when the alert first went (SNOW-1496), and keeps the stored landing
url. The push copy is built from the account's places **as they are now**
for each day of the message: its pins with that day's trips folded in, as
a send builds them; a region no current place covers (a removed favourite,
a deleted trip) is named by the region (SNOW-1550). The email is built
from the same current places and labels (SNOW-1552): its subject names
them and each has a row with the level and lead problem its send-log row
recorded. A resend has no day before to compare with, so its rows name no
move. It runs from the ops tools, so an
operator can test delivery or make up for an alert that never showed. See
[`management-commands.md`](management-commands.md).

## Going public

The record of SNOW-1361, in order:

1. **Email (12 Nov 2026).** Hugo confirmed the provider behind
   `EMAIL_HOST` and SPF, DKIM and DMARC for the `ALERTS_FROM_EMAIL`
   sender. His condition for the first live sends: he is the only account
   on production with alerts on.
2. **Copy (the SNOW-1361 PR).** The help page's accounts topic says
   alerts exist, what they send and links `/account/settings/`; the
   `/compare/` alerts row is `YES` (SNOW-943's change, folded in) and the
   comparison no longer lists alerting as a weakness.
   `tests/public/test_no_bulletin_alert_claims.py` flipped from "no
   promise of alerts" to "no denial of alerts", and scans
   `apps/public/competitor_matrix.py` too.
3. **Ops, on production after the PR ships** (Hugo):
   read a replayed season at `/_alerts-replay/` in both modes; widen
   `bulletin_alerts` in the admin (default: 10% for two days, then
   everyone); then turn on `schedule_send_bulletin_alerts`.
4. **Later.** Remove the flag gate from the code once it has held at 100%
   for a week. `sync_waffle_flags` never re-scopes an existing flag, so the
   manifest's `superusers: true` stays until then; only its note changed.

Deferred: the NEW tag on
cards.
