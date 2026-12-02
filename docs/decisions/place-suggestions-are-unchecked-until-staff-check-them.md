---
name: place-suggestions-are-unchecked-until-staff-check-them
description: PlaceSuggestion — readers suggest a place's facts, shown unchecked until staff check or reject them; 10 a day; user data, never synced
status: current
last-reviewed: 2026-12-01
---

# Place suggestions are unchecked until staff check them

SNOW-1610. Builds on
[a place is listed before it is curated](a-place-is-listed-before-it-is-curated.md):
a place starts with a name and a point, and this lets the people who ski
there fill it in.

## Decision

**Any signed-in reader can suggest a fact for a place, with a source.** The
facts are lifts, base lift height, top lift height, website and one sentence
on why it matters (`PlaceSuggestion.FIELD`). Lifts and heights are whole
numbers, the website is an http or https address and the sentence is at most
255 characters. A source is always required. Pistes cannot be suggested, and
neither can a resort's curated facts.

**Everyone sees a suggestion at once, marked unchecked.** The place's sheet
shows an open suggestion in amber (`includes/_unchecked_tag.html`): "You ·
unchecked" to its sender, "From a skier · unchecked" to everyone else. Where
several readers suggested one fact, a reader sees their own, else the newest.
An unchecked website is never a link.

**Staff check or reject every one**, from the admin (`PlaceSuggestionAdmin`,
through a preview of what the sheet will then show) or from chat
(`list_place_suggestions`, `check_place_suggestion`,
`reject_place_suggestion`). Both go through
`apps.locations.services.place_suggestions`, the only writer of `status`, and
each decision records an admin `LogEntry`. A checked fact reads "From skiers ·
checked", loses its Add and lights **Described** on the status ladder; an
unchecked one never lights it. A rejected one leaves the sheet and its sender
is emailed, by a task enqueued on commit (invariant 3).

**"Not a ski village?" is a suggestion too** (`REMOVAL`), once per reader and
place whatever became of it. Only its sender sees that it was sent. Checking
it takes the place off the list through `places.unlist_place`, the step
`remove_place` takes: the row stays, and readers who saved it keep it.

**The rules are constraints as well as checks.** Three partial unique
constraints: one OPEN suggestion per (reader, place, fact), one CHECKED value
per (place, fact), and one REMOVAL per (reader, place). A reader may send at
most 10 in any 24 hours, removals included (Hugo, 1 Dec 2026), counted
exactly under a lock on their user row; the submit view also limits 10 a
minute. Past either, the reader is told and nothing is saved.

**Senders are anonymous to other readers.** Whether a suggestion is "You" is
decided on the server (`suggestion.user_id == request.user.id`), the sheet is
`private, no-cache` and network-only in the service worker, and no sender's
identity or source reaches the sheet. Only staff see who sent one.

## Suggestions are user data: a second exception

[Reference data has one source of truth](reference-data-has-one-source-of-truth.md):
what a signed-out visitor sees on the map comes from the service. Anonymised
community reports (`FieldObservation`) are the first exception — user data
that signed-out visitors see. **Place suggestions are the second.** They are
written by this instance's readers and checked by its staff, so they stay on
the instance they were made on (`bin/sync-staging-data` clears staging's and
never copies production's), and staging does not show production's checked
facts. Checked facts are not copied onto a resort when a place is curated
into one.

## Why

- **The people who ski a village know its lifts.** Staff cannot research
  every place the bulk import lists (SNOW-1609); readers can, if what they
  send is shown at once and plainly marked as not yet checked.
- **Unchecked is said, not hidden.** Holding a suggestion back until it is
  checked would leave the sender wondering whether it arrived; showing it
  unmarked would present a stranger's claim as Snowdesk's.
- **One writer of status.** The admin and the ops tools share the service, so
  a check means the same thing from either, and the audit trail is one.
- **The mutation queue is not used.** The sender needs the 400, 409 or 429 at
  once; a queued post would accept a suggestion the server then refuses.

## Consequences

- When one open suggestion for a fact is checked, the others for that fact
  stay in the queue for staff to reject.
- Deleting a place deletes its suggestions; deleting an account keeps its
  checked facts, with no sender.
- Checking is refused once a place has become a resort or been removed.
