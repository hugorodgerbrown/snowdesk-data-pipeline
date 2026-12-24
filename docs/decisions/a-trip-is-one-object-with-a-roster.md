---
name: a-trip-is-one-object-with-a-roster
description: Trip is one row with a TripParticipant roster, never copied per person; the geometry is a snapshot and the meeting point a per-trip Location
status: current
last-reviewed: 2026-12-23
---

# A trip is one object with a roster

## Decision

**A `Trip` is one row, and everybody on it is a `TripParticipant` pointing at
that row.** It is never copied per recipient, the way a `Route` is.

Four rules follow from it, and each is enforced in code:

- **The organiser gets a participant row at creation.** `Trip.created_by`
  names them, but they are *also* on the roster, so "everyone on this trip"
  is one relation — `Trip.objects.for_user()` filters on
  `participants__user` and needs no union.
- **Organiser-ness is derived, never stored twice.**
  `trip.created_by_id == viewer.pk`, computed where it is read. There is no
  `is_organiser` column that could disagree with the FK.
- **The route geometry is a snapshot**, copied onto the trip at creation and
  never re-read through `Trip.route`. That FK is provenance only.
- **The meeting point is a `Location` minted for that trip alone**, with no
  name, no kind, and `on_delete=PROTECT`.

Since SNOW-1562 a trip may carry a recording, made from an uploaded GPX
with times and copied onto it under the same snapshot rule. Since
SNOW-1569 whether a trip has happened is `Trip.has_happened`, derived from
its notes, its observations and a recording with times by
`recompute_has_happened`, never set by hand. See
[a-trip-is-a-day-a-route-is-a-line](a-trip-is-a-day-a-route-is-a-line.md#one-object-derived-happened-no-submit-snow-1569).

## Why

**Because everyone on a trip is meeting each other.** `RouteShare` copies
because a route is a *file* — handing it to a friend gives them their own,
which they can rename or delete without touching yours, and that is exactly
right. A trip is the opposite: one place, one time, one group. A copy per
person would produce five unrelated rows describing one meeting, with no way
to answer "who is coming", and it would destroy the relation a later groups
feature would be built from at the moment it is created.

**Because the organiser gets on the roster or every query gets a special
case.** The alternative — the organiser is `created_by` and nobody else —
means each roster count, each list and each template loop has to remember to
add one. One of them eventually will not.

**Because a trip must not change under the people who joined it.** The
snapshot is the load-bearing half. If the page read through `Trip.route`,
then renaming a route would rename everybody's trip, editing one would move
the line they agreed to ski, and deleting one would empty a page four people
have in their calendar. Copying seven fields at creation makes a trip a
statement of what was shared, which is what a plan sent to other people has
to be.

`ascent_m` and `descent_m` are copied **as null when they are null**. `Route`
is explicit that null means "the source file carried no elevation data", not
"flat", and flattening one into the other is a safety-relevant lie about
terrain somebody is about to ski.

**Because `PROTECT` is what makes the orphan sweep honest.**
`apps.locations.services.orphans.delete_location_if_orphaned` (shared by
favourites, trips and observations since SNOW-1170) asks the database
whether anything still references a location, by attempting the delete and
catching `ProtectedError`. That probe is correct only while *every* referent
of `Location` protects it. A `SET_NULL` or `CASCADE` trip would answer "no,
nothing references this" while still pointing at the row — and would break
the sweep for favourites and observations, not just for trips.

The meeting point is minted per trip rather than reused via
`anchor_location()`: two groups meeting at the same lift station are two
rows, and a shared row would mean one organiser's edit moved the other
group's meeting point.

**Because the day and the time are wall-clock.** `date` and `start_time` are
a plain `DateField` and `TimeField`, never combined into an aware datetime.
This looks like a breach of the project's tzinfo convention and is not one —
neither field is a datetime. Converting would be the bug: "07:30" is what
the organiser typed and what everybody standing at the lift station reads
off their own watch, and rendering it through a friend's phone timezone
would show a group member abroad a different time for the same meeting.

## Consequences

- **A trip has one link, not many.** `TripShare` is not a model; the token
  lives on `Trip` (SNOW-821). `RouteShare` is a separate table because a
  route is handed out in many independent grants, each worth auditing; a
  trip has one roster, so it has one link. The cost is stated rather than
  hidden: no per-link audit trail, and no way to hand two groups different
  links. Neither is a thing a trip needs — the roster is the record of who
  came. Sharing a trip that already has a link **rotates** it, which is the
  organiser's whole revoke-and-reshare and the reason a link sent to the
  wrong person is recoverable. Since SNOW-1584 it is the only one: Stop
  sharing and `trips:share_revoke` are gone.
- **The link lasts until the day after the trip** (SNOW-1584,
  [a-trip-link-lasts-until-the-day-after](a-trip-link-lasts-until-the-day-after.md)).
  Shared before the day, it works until the end of the day after it; on the
  day or later, for 24 hours from the share (`share_expiry_for`). Until
  SNOW-1584 it ran `TRIP_SHARE_MAX_AGE_DAYS` (30) past the trip's date.
  `ROUTE_SHARE_MAX_AGE_DAYS` measured from the mint because a route has no
  date of its own (SNOW-1733 retired it: a line's link never expires); a
  trip does, and a mint-time window would kill the link of a trip planned
  three months out before the day it exists for.
- **The share page is `noindex`, and robots.txt is left alone.**
  `Disallow: /trips/` would prefix-match `/trips/s/<token>/` and block the
  unfurlers a share link exists to serve. `noindex` is the correct
  instrument for an unguessable URL, and it lives in
  `includes/_page_meta.html` beside `sharing` because that partial is the
  one emitter for head metadata.
- **The organiser cannot leave their own trip**, and cannot remove anybody
  else (SNOW-822). A trip whose organiser is not on it is incoherent —
  nobody is answerable for the plan, and the roster no longer holds the
  person whose name answers "who sent me this" — so a leave from them is
  409 with a message pointing at Delete. Removal is a moderation surface
  with its own questions (who is told, what they see, whether they can
  rejoin) for an object that lasts one day, so there is no service function
  for it at all. Deleting the trip is the one exit, and it removes it for
  everyone — which the delete confirmation says out loud, naming the number
  of other people.
- **~~Anyone holding the link sees the COUNT; only participants see the
  NAMES~~ — SUPERSEDED by SNOW-848. Nobody sees either.** The rule was:
  a link travels, forwarded out of one group chat and into another, and
  the people on the roster did not agree to be listed to whoever it
  reached, so joining is what earns the group's names. SNOW-848 answered
  the same worry more simply by taking the whole roster surface off both
  pages. A trip is a shareable ITEM rather than a social event: someone
  plans a tour, sends the link, and whoever opens it saves it to their own
  trips. There is no count, no names list, no going state, and no act that
  earns any of them. `roster_names_visible_to` and `roster_for` survive as
  services with no rendering caller; `apps/trips/templates/trips/partials/
  _trip_roster.html` is gone.

  **The organiser is still named to everyone**, and is now the only social
  fact a trip surface carries: the eyebrow reads "Marta's trip" (or "Your
  trip" to the person who wrote it) and the notes card reads "Notes from
  Marta". Their name is already the answer to "who is this from", and
  withholding it would make the page more anonymous than the message that
  carried it. A person is named by their `display_name`, or by the LOCAL
  PART of their email — never the whole address, which is what an account
  signs in with. That rule moved out of `TripParticipant.display_label`
  and into `display_label_for` in `apps/trips/services/participants.py`,
  because the eyebrow names `trip.created_by`, who is reached without a
  roster row.

  **The rows are still written**, and reading their absence into the UI
  would be a mistake: `TripParticipant` is what `Trip.objects.for_user`
  filters on, so it is still how the site knows whose agenda a trip
  belongs on. What "join" and "leave" mean to a reader changed — they are
  "Join this trip" and "Leave this trip" — and what the page says
  about the other rows is now nothing.

  **One count survives, to the organiser only**: the delete confirmation
  still names how many other people hold the trip, because a destructive
  action has to state its blast radius and "everyone" is vaguer than a
  number.
- **Save is addressed by TOKEN and remove by UUID** (`trips:join` and
  `trips:leave`, whose endpoint names predate SNOW-848's relabelling).
  Holding a live link is the whole access rule for saving, and the token
  is the only identifier a non-saver has been given; the uuid keys the
  participant-scoped endpoints, so a link-holder must never see one. `/trips/<uuid>/` 404s for
  them, and `/trips/s/<token>/` is their surface.
- **A signed-out recipient gets a sign-in link and nothing more.** SNOW-764
  needed `PENDING_SESSION_KEY`, a bounded per-browser pending list and two
  widened endpoints only because a shared route had nowhere to be *seen*
  before it was claimed. A trip has a page, and the page shows the plan
  before it asks for anything, so the whole pending-claim apparatus is
  unnecessary here.
- **Account erasure has to delete organised trips in Python.**
  `Trip.created_by` is `CASCADE`, and a bulk cascade runs no Python, so each
  trip's minted meeting-point `Location` would survive the account that
  created it. `apps.accounts.services.deletion.erase_account` calls
  `delete_trips_for_user` beside `delete_favourites_for_user` for exactly
  this reason.
- **`/trips/<uuid>/` is a page**, which is a third exception to
  [`two-documents-and-a-map`](two-documents-and-a-map.md). A trip is
  authored to be *sent*, so its link has to unfurl as a card and open as
  something a recipient can read before being asked for anything.
- **The snapshot freezes what a PERSON can change, and stops there**
  (SNOW-910). Seven fields are copied because the organiser can rename
  their route or delete it, and neither may reach into a plan other people
  are holding. A DERIVED fact about fixed ground is not in that class:
  `Route.slope_samples` — the steepness of the terrain under the track
  ([a-slope-segment-is-the-shared-record](a-slope-segment-is-the-shared-record.md))
  — is deliberately NOT a `Trip` column, and `save_trip_route` enqueues
  sampling for the copy instead of inheriting a record. (SNOW-962 later
  added the column, and SNOW-1738 retired `save_trip_route`.) Nothing a trip
  surface draws reads it: the trip page (behind its own URL and its share
  link alike, SNOW-1584) draws the line plain, and it is the routes feed
  that is coloured.

  **Neither geometry is editable, and that is what makes the re-sample
  exact rather than merely acceptable.** A trip's snapshot is written once
  by `create_trip` and has no writer afterwards — `update_trip` takes no
  geometry argument and says so, `TripForm` backs create and edit with the
  same fields precisely because the snapshot is excluded from both, and
  every snapshot field is in `TripAdmin.readonly_fields`. A `Route` is the
  same: `create_route` and `delete_route` are the only services, so a
  track is renamed or deleted, never redrawn. So a record sampled at trip
  creation and a record sampled at save time answer the same question
  about the same ground, and a `Trip.slope_samples` column would have been
  harmless but useless. Were the geometry ever made editable, the column
  would become the hazard rather than the saving — a stale steepness claim
  over a redrawn line, on a safety surface — and the re-sample would be
  the only correct answer. It is the right answer under both regimes,
  which is why it is the one taken.

  A future field faces the same question: is this the organiser's to
  change, or is it an answer about ground that does not move? Only the
  first belongs in the snapshot.
- **A trip is the first interactive multi-user object.** Everything else the
  map holds is one account's own data drawn on shared reference data. The
  next such object should read this file rather than re-argue it.
