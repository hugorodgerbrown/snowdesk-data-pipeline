---
name: a-first-launch-shows-what-snowdesk-does
description: First-launch intro (#map-intro, map_intro.js), once on an installed phone; ?intro; Where to start; the phone homepage (#home-intro)
status: current
last-reviewed: 2026-12-30
---

# A first launch shows what Snowdesk does

> Amended by SNOW-1779: help mode and the old map tour are gone. Avalanche bulletins' Show me opens the region, and Routes' opens the Routes panel, on every screen; the walkthrough of the menus follows Get started.

## Context

Since 30 Nov 2026 the installed app opened straight onto the map, and the
"?" menu's "Where to start" opened "What's the plan?" (SNOW-1573,
[`a-first-visit-asks-whats-the-plan.md`](a-first-visit-asks-whats-the-plan.md)):
four tasks, each handed to a guide. Nothing said what Snowdesk does. A
newcomer who installed the app saw a map and a row of roundels, with no
hint that it holds bulletins across four countries, a week of forecasts,
terrain, routes, alerts, offline maps and an AI connector.

Hugo chose a picture intro (SNOW-1729, mockup `get-started-intro/7-eight-cards.png`):
a full-screen card on a greyscale mountain, a headline (first "Know your
line, stay avi-savvy.", now "Know your line before you leave.", SNOW-1730),
eight picture cards that swipe sideways, and Get started.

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
   `apps/public/map_shared.py` `intro_cards` (in `apps/map/views.py` until
   SNOW-1730) hands each card's `key`, `image` and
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
   On a phone with the bar by subject (SNOW-1756), bulletins opens the
   region with no help mode and Routes opens the Routes panel. There Get
   started or Escape hands over to the walkthrough of the menus, once per
   device, and after "Where to start" every time; a Show me never does
   (SNOW-1771; "One map, five panels" before it).
   `snowdesk:map-intro-closed` carries the `choice` and the `trigger` that
   opened the intro (`auto`, `replay` or `link`), which `phone_guide.js`
   reads ([`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md)).
6. **It is a map overlay.** It registers with `window.pwaMapOverlays`; the
   installed app's "Turn on alerts?" and the slopes notice wait while it is
   up, and the tab bar is `inert` under it. It loads before
   `pwa_install.js`, so it has opened before the alerts card looks.
7. **Offline first launch draws every card.** The shell warm keeps the
   page's `<img src>` and `<video poster>` stills (`sw.js`
   `PAGE_IMAGE_PATTERN`); the `.mp4` is never cached, so offline the
   weather card shows its poster.

## The phone homepage is the intro

SNOW-1730 (Hugo, 23 Dec 2026, mockup `get-started-intro/1730/1-mobile-homepage.png`):
on a screen under 768 px, `/` shows the intro and nothing else on the
page. No nav, no footer, no daily read, 3D card or feature panels.

1. **One partial, two modes.** `home.html` renders `_map_intro.html` with
   `mode="page"` (`#home-intro`) in a `md:hidden` wrapper, and gives the
   nav, the long page and the footer `hidden md:block`. From 768 px up,
   tablets included, the homepage is unchanged; `page_meta` is the same at
   every width, so search results and share cards keep the homepage's
   title and description.
2. **No dialog, no guides.** The homepage has no map, so each Show me is a
   plain link to a page showing the same thing: bulletins
   `/map/#CH-4115` (Martigny–Verbier), 7-day forecasts Mont Fort on the
   map (`/map/?weather=…`, the forecast card's link), Routes the example
   route while one is set. Get started links to `/map/`, and a Sign in
   pill (Account, to `/account/`, once signed in) sits beside the mark.
   Nothing opens or closes and no seen key is written.
3. **Shared pieces.** `INTRO_CARDS` and `intro_cards` moved to
   `apps/public/map_shared.py`, which both apps may read; the `.map-intro*`
   rules moved to `src/css/main.css`, since the homepage loads no
   `map.css`; the dots moved to `static/js/intro_carousel.js`, loaded by
   the map's bundle before `map_intro.js` and by the homepage before
   `home_intro.js`. The cards' example flag on the homepage is the cached
   one the homepage already reads, so the only new query is the
   `weather_page` flag's.
4. **The same headline everywhere.** "Know your line before you leave."
   replaced "Know your line, stay avi-savvy." in both modes, and the top of
   the picture is darker in both, so the mark and headline read over snow.
5. **Analytics.** The homepage sends `map.intro.shown` with `trigger:
   home`, once on load below 768 px, and `map.intro.chosen` for Get started
   and each Show me.

## Consequences

- `map.welcome.chosen` is gone. `map.intro.shown` (`trigger`: auto, replay,
  link), `map.intro.card` (`index`, `key`; once per card per showing) and
  `map.intro.chosen` (`choice`: start, region, resort, example, routes, close;
  `index`) replace it; shown and chosen are the onboarding funnel's fivebar
  goals.
- The `.map-tour-offer*` card classes stay, unrenamed, for the "?" menu and
  the slopes notice; only the rules for `#map-tour-offer` itself went.
- The desktop installed app gets no automatic intro; "?" and the link still
  show it there.
- Help mode, the Map tour and the guides are unchanged and stay under "?",
  except on a phone with the bar by subject.
- A phone visitor to `/` meets the intro before the map; the long homepage
  (daily read, 3D card, feature panels) is desktop and tablet only.
