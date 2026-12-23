---
name: a-first-visit-asks-whats-the-plan
description: Map onboarding card "What's the plan?" — opens only from "?" → "Where to start" since 30 Nov 2026, no first-visit landing
status: historical
last-reviewed: 2026-12-23
---

# A first visit asks "What's the plan?"

> **Superseded by SNOW-1729 (23 Dec 2026):** "What's the plan?" is gone. "?"
> → "Where to start" opens the first-launch intro, which also opens by
> itself on the installed app's first launch on a phone or tablet. See
> [`a-first-launch-shows-what-snowdesk-does.md`](a-first-launch-shows-what-snowdesk-does.md),
> which carries forward the hand-offs of decision 2 as the cards' Show me.

> **Amended 30 Nov 2026: the card no longer opens by itself.** Hugo: the Help
> menu is more useful than a card that opens on arrival, so "What's the plan?"
> opens only from "?" → "Where to start". A first visit lands on the plain
> map. Points 1 and 4 below are history: the landing, its gates
> (`snowdesk.map.tour-offer`, `?tour-offer=1`) and the settled signal
> (`data-map-welcome-settled`, `snowdesk:resort-guide-ended`,
> `snowdesk:example-guide-ended`) are gone. The installed app's "Turn on
> alerts?" card waits only while the card is open. Points 2, 3 and 5 stand.

## Context

From 18 Nov 2026 a first visit to `/map/` landed on help mode, every control
named ([`a-first-visit-lands-on-help-mode.md`](a-first-visit-lands-on-help-mode.md)).
The region, resort and route guides sat behind "?" → "Show me the panels".

User feedback (27 Nov 2026): Snowdesk was great once someone showed them
around, but on their own it was not clear when or how to use it. Help mode
says what each button is, never what to do first. Hugo: the labels, the tour
and the guides are good, but they all sit behind help; it needs a simple
opener that asks what the visitor wants to do (not literally). Of three
mockups (an intent card, a search-led opener, a card of moments) he chose
the intent card (project files `onboarding/1-map-opener-directions.png`).

The "Explore Snowdesk" card of SNOW-1117 and SNOW-1230 was also a first-visit
card, and Hugo found it muddled. This one differs in that every row is a task
the visitor came to do and hands off to a guide that already exists, and it
has a plain way out.

## Decision

1. **A first visit opens on "What's the plan?"** (`#map-tour-offer`,
   `static/js/map_tour_offer.js`). The landing keeps every gate it had: once
   per device under `snowdesk.map.tour-offer`, after the map settles, never
   on a deep link or over a busy screen, `?tour-offer=1` to force it.
2. **Each row is a hand-off.**
   - *Check the danger* turns help mode on, then opens the first popular
     resort's region (`apps/map/resort_guide.py`, Verbier), so help mode's
     sheet guide numbers the bulletin. Out of season the map first moves to
     the resort walkthrough's day and back when help mode ends.
   - *Find my resort* starts the "Find a resort" walkthrough
     (`snowdesk:resort-guide-requested`). It needs no sample resort.
   - *Plan a tour* is the `routes:example` link to the example walkthrough,
     shown only while an example is set.
   - *Just show me the map* closes it on the plain map (Hugo's call): help
     mode is not turned on. The corner "×" is gone, as a second way to say
     the same thing.
3. **One "?" entry.** "Where to start" replaces "Show me the panels" and
   opens the same card. It is always shown, since Find my resort always is.
4. **The settled signal follows the hand-off.** `data-map-welcome-settled`
   (SNOW-1513) lets the installed app's "Turn on alerts?" card open only once
   nothing from the landing is on screen: at once on Just show me the map,
   Escape or another overlay; after Check the danger, when help mode ends
   (and the coachmark tour its "Tour" opened has closed); after Find my
   resort, on `snowdesk:resort-guide-ended` (Exit, or the finish card's
   Done). Plan a tour leaves the page: `routes:example` redirects to a deep
   link with `?example=1`, and that visit waits for
   `snowdesk:example-guide-ended` (Exit, or the finish card closing) rather
   than settling at once, because the example walkthrough is not a map
   overlay. A walkthrough wait is capped at five minutes, so a guide that
   fails to start cannot hold the alerts card back for the whole visit.
5. **Carried forward from 18 Nov 2026:** the coachmark tour follows the
   screen (the map, then Find, Move and Help) and each ring takes its
   target's own corner radius (`map_help.js` `ringRadius`). The exploded
   layers still open only at `/map/?layers=exploded`.

## Consequences

- `map.welcome.chosen` keeps its choices (`region`, `resort`, `example`,
  `close`), now read as Check the danger, Find my resort, Plan a tour and
  Just show me the map; `resort` means the walkthrough, not a resort sheet.
- Help mode is reached only from "?" now; the landing sends no help-mode
  request of its own.
- With no example route set, the card offers two tasks and the way out.
