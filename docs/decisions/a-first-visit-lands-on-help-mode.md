---
name: a-first-visit-lands-on-help-mode
description: First-run map onboarding — a first visit lands on help mode; "Show me the panels" demo; tour order and fitted rings
status: historical
last-reviewed: 2026-11-27
---

# A first visit lands on help mode

> **Superseded by SNOW-1573 (27 Nov 2026):** a first visit now opens on
> "What's the plan?", and "Show me the panels" became "Where to start". See
> [`a-first-visit-asks-whats-the-plan.md`](a-first-visit-asks-whats-the-plan.md),
> which carries forward decision 3 (the tour's order and fitted rings).

## Context

On v75 a first visit to `/map/` landed on the "Explore Snowdesk" card
(SNOW-1117, made task-led by SNOW-1230): Find a resort, Explore an example
route, Explore the map. Hugo found the first run muddled (18 Nov 2026):

- The card was the first thing a new reader met, before they knew what any
  control on the map was.
- Its example-route row disappears whenever no example share is live
  (`RouteShareQuerySet.example()`), which left the card offering one task
  and a dismiss.
- The "Find a resort" walkthrough's lead wrapped its step count in a
  narrow search dropdown.
- The "?" menu held three overlapping ways in: "Show me around again" (the
  card), "What is everything on the map?" (help mode) and "Show map demo"
  (the exploded layers, `?layers=exploded`).

## Decision

1. **A first visit lands on help mode.** `static/js/map_tour_offer.js`
   keeps the card's gates (once per device under `snowdesk.map.tour-offer`,
   after the map settles, never on a deep link or over a busy screen,
   `?tour-offer=1` to force it) and at that moment dispatches
   `snowdesk:map-help-mode-requested` instead of showing a card. Every
   control is named, and the bar offers the tour. `data-map-welcome-settled`
   waits for `snowdesk:map-help-mode-ended`, which `map_help_mode.js` sends
   from `leave()`, and then for the coachmark tour if help mode's "Tour"
   opened it, so the installed app's first-launch card never opens over
   either.
2. **One demo entry in the "?" menu.** "Show me the panels" replaces both
   "Show me around again" and "Show map demo" (Hugo chose this on 18 Nov
   2026). It opens `#map-tour-offer`, now "What the panels show": A region,
   A resort and, while an example is set, A route. The region and resort
   rows turn help mode on and then open the first popular resort
   (`apps/map/resort_guide.py`, Verbier) or its region, so help mode's
   sheet guide numbers the panel as it opens. Out of season the map first
   moves to the resort walkthrough's day (`resort_guide_date`, the
   example's day with a full bulletin) and back when help mode ends. A
   route is the example
   walkthrough, unchanged. The menu leaves the entry out when there is
   nothing to show. On a desktop help mode's key card now sits beside a
   sheet docked on the left (`map_help_mode.js` `placeGuide`), where its
   old place at the top left covered the parts it numbers.
3. **The coachmark tour follows the screen.** Its steps read the map
   (colour, a region, the day), then Find (search, Saved), Move (zoom and
   north, locate, Layers, 3D) and Help. "Find your way", one step whose
   three rings sat in three corners, is split where the sweep reaches each
   control. Each ring takes its target's own corner radius
   (`map_help.js` `ringRadius`); the old ratio rule drew a tall sheet as an
   oval spilling off its sides.

## Consequences

- The exploded-layers explainer still opens at `/map/?layers=exploded`;
  nothing on the map links to it.
- The "Find a resort" walkthrough is reached from the example walkthrough's
  finish card, not from a first visit.
- `map.welcome.chosen` now reports the demo card's choice (`region`,
  `resort`, `example`, `close`); the landing itself sends no event.
- The example route is user data, set per environment by
  `set_example_route --commit`. When production has none, the demo card
  shows two rows rather than three.
