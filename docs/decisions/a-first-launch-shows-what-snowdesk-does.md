---
name: a-first-launch-shows-what-snowdesk-does
description: First-launch intro (#map-intro, map_intro.js) — what Snowdesk does, once on an installed phone or tablet; ?intro; Where to start
status: current
last-reviewed: 2026-12-23
---

# A first launch shows what Snowdesk does

## Context

Since 30 Nov 2026 the installed app opened straight onto the map, and the
"?" menu's "Where to start" opened "What's the plan?" (SNOW-1573,
[`a-first-visit-asks-whats-the-plan.md`](a-first-visit-asks-whats-the-plan.md)):
four tasks, each handed to a guide. Nothing said what Snowdesk does. A
newcomer who installed the app saw a map and a row of roundels, with no
hint that it holds bulletins across four countries, a week of forecasts,
terrain, routes, alerts, offline maps and an AI connector.

Hugo chose a picture intro (SNOW-1729, mockup `get-started-intro/7-eight-cards.png`):
a full-screen card on a greyscale mountain, the headline "Know your line,
stay avi-savvy.", eight picture cards that swipe sideways, and Get started.

## Decision

1. **The intro replaces "What's the plan?".** `#map-intro`
   (`apps/map/templates/public/partials/_map_intro.html`,
   `static/js/map_intro.js`) is a full-screen dialog over the map and the
   site chrome. "?" → Where to start opens it, signed in or not, at any
   width; `/map/?intro` opens it on any device, so the link can be sent to
   people already registered, and leaves the address bar at once.
2. **It opens by itself once per device, on the installed app on a phone
   or tablet.** `map_intro_core.shouldAutoOpen`: installed (`display-mode:
   standalone` or `navigator.standalone`), a coarse pointer and a screen
   whose short side is at most 1024 px, so a tablet in landscape counts and
   a desktop's installed app does not (Hugo, 23 Dec 2026). The device's key
   is `snowdesk.map.intro-seen`, written on Get started, a Show me, Escape
   or any other close.
3. **Never over a link that opens something.** A region hash or any arrival
   parameter the map acts on (`DEEP_LINK_PARAMS`: `route`, `route_share`,
   `route_upload`, `trip`, `trip_share`, `favourite`, `resort`, `panel`,
   `weather`, `example`, `layers`, and `downloads` and `fly`, which
   `map_downloads_manager.js` and `map_3d_flight.js` read) keeps it shut. The core reads the URL the
   page arrived on at parse time, first among the map's scripts
   (`bundles/map_surfaces.txt`), because the tab bar and `map.js` take
   their parameters off the address bar as they boot.
4. **The cards are data in the view, words in the template.**
   `apps/map/views.py` `intro_cards` hands each card's `key`, `image` and
   `show_me`; the heading and line are chosen by key in the partial, under
   `{% trans %}`. The pictures (2:1) and the hero live in
   `static/img/intro/`. The weather map's card is a muted loop
   (`weather.mp4`) over its still, shown only to a reader who can open the
   weather page (staff, or the `weather_page` flag); under
   `prefers-reduced-motion` it is the still alone. The set is expected to
   change after launch; adding or swapping a card is a line in
   `INTRO_CARDS`, a branch in the partial and a picture.
5. **Show me keeps the old hand-offs.** Avalanche bulletins turns help mode
   on and opens the first popular resort's region (out of season, on the
   resort walkthrough's day); 7-day forecasts starts the Find a resort
   walkthrough; Routes links to the example route while one is set.
6. **It is a map overlay.** It registers with `window.pwaMapOverlays`; the
   installed app's "Turn on alerts?" and the slopes notice wait while it is
   up, and the tab bar is `inert` under it. It loads before
   `pwa_install.js`, so it has opened before the alerts card looks.
7. **Offline first launch draws every card.** The shell warm keeps the
   page's `<img src>` and `<video poster>` stills (`sw.js`
   `PAGE_IMAGE_PATTERN`); the `.mp4` is never cached, so offline the
   weather card shows its poster.

## Consequences

- `map.welcome.chosen` is gone. `map.intro.shown` (`trigger`: auto, replay,
  link), `map.intro.card` (`index`, `key`; once per card per showing) and
  `map.intro.chosen` (`choice`: start, region, resort, example, close;
  `index`) replace it; shown and chosen are the onboarding funnel's fivebar
  goals.
- The `.map-tour-offer*` card classes stay, unrenamed, for the "?" menu and
  the slopes notice; only the rules for `#map-tour-offer` itself went.
- The desktop installed app gets no automatic intro; "?" and the link still
  show it there.
- Help mode, the Map tour and the guides are unchanged and stay under "?".
