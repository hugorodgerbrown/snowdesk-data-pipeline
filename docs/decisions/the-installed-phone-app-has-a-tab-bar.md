---
name: the-installed-phone-app-has-a-tab-bar
description: Installed phone app tab bar (Map · Today · Saved · Help), standalone under 640px, Today card tab panel, Saved tabs, .app-hidden
status: current
last-reviewed: 2026-12-28
---

# The installed phone app has a tab bar

> **Behind the `phone_tabs` flag** (SNOW-1754) the bar's four tabs give way
> to five by subject, and the sun, "?" and (i) return to the map:
> [`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md). The gate
> is the same, and `phone_tabs_browser` gives that bar to phone browsers too
> (SNOW-1768).

**Decision.** In the installed app on a phone — `(display-mode: standalone)
and (max-width: 639.98px)` — every page carries a bottom tab bar of four
tabs: **Map · Today · Saved · Help** (SNOW-1476; Today left in SNOW-1479
and came back on 15 Nov 2026, below). Everywhere else (a phone
browser, a tablet, a desktop) nothing changes: the bar is rendered but
`display: none`.

- **Map** closes whatever tab panel is open and gives the map back.
- **Today** opens the Today card, the Today page's own cards over the map
  (SNOW-1507, [`today-is-one-body-in-two-shells.md`](today-is-one-body-in-two-shells.md)):
  a tab panel beside Saved and Help, from just under the date row down to
  the bar. It was a link to the Today page (`/today/`, SNOW-1497) from
  15 Nov 2026 until then; the page still lights it. It carries the alert
  dot, mirrored from the hidden sun roundel; opening the card or the page
  clears it (`static/js/today_seen.js`).
- **Saved** opens Places, Routes, Trips, Observations or Downloads,
  whichever was last used (Places by default); five icon tabs in each header
  (`_saved_tabs.html`, Downloads the fifth since SNOW-1518) swap between
  them in place: the card stays put, at
  the same height, and only its content changes. Only the selected tab
  shows its name.
- **Help** opens the map's own "?" menu (`_map_help_menu.html`, through
  `window.pwaMapHelpMenu`), the phone card it is in a browser too
  (SNOW-1486). In this app only it gains **Map key**, which opens the (i)
  legend card (`window.pwaMapLegend`), and the footer's legal line.
- Downloads, whose frame roundel this app hides, is Saved's fifth tab
  (SNOW-1518), so the Saved tab reaches it. The layers menu's **Downloaded
  areas** row (`_map_layers_downloads_row.html`) still opens it: its left
  half opens Saved › Downloads, its switch shows the areas on the map, as on
  Steep terrain's row. The row is the same on the web. Before SNOW-1518 the
  row was this app's only way in.

Items shown only in this app carry `.app-only`, which a negated copy of the
gate hides everywhere else; items hidden only in this app carry
`.app-hidden`, which the gate itself hides (SNOW-1479). Where a phone browser
has the bar by subject it reads both classes the same way;
`.installed-only` and `.installed-hidden` are for the app alone. The account stays in
the header's avatar menu, unchanged from the web except that its Trips
and Today entries are `.app-hidden`: Trips is a Saved tab here, Today a tab
of its own.

Saved and Today are **tab panels**, opened and closed by their tabs, and
they and Help change places in place (SNOW-1507). Since SNOW-1486 it
is the phone card every phone shares, at half or full above the bar, with
its × ([`one-sheet-design-on-a-phone.md`](one-sheet-design-on-a-phone.md));
the gate keeps only the bar's offsets. Help is the "?" card, which rises
over a tab panel. On the map the tabs are
buttons (`static/js/app_tabbar.js`); on every other page they are links to
`/map/?panel=today|saved|help`, which the script opens and strips from the
URL (`?panel=today` opened Saved on Places from SNOW-1479 until SNOW-1507). In that mode the bar replaces the site footer, the Today roundel, the
Saved rail (SNOW-1520; the "yours" capsule before it), and the "?" and (i) roundels, which the tabs and the
"?" menu make redundant; zoom and compass drop to the bottom row. Signed out all four tabs still show: Saved opens
the favourites sheet's own sign-in prompt. Each tap on a tab is counted as
`map.tab.tapped` (`static/js/app_tab_taps.js`, SNOW-1758).

**Saved's header (SNOW-1479).** In the app a Saved sheet's header is just
the five tabs and a **+** roundel (`_saved_add_roundel.html`); its title,
subtitle, section label and the foot's add button the + replaces are
hidden, and its × was `.app-hidden` until SNOW-1486 titled it **Saved
items** and showed the × here too. Since SNOW-1481 the same Saved panel
opens from the star on every other screen
([`saved-is-one-panel-on-every-screen.md`](saved-is-one-panel-on-every-screen.md)),
and the Saved logic lives in `saved_panel.js`
(`pwaSavedPanel`), which `app_tabbar.js` calls. Each + does its list's add: **Places** drops a pin,
**Routes** opens the Find / Create / Upload menu, **Trips** opens a menu
headed "Plan a trip from" listing the reader's own routes, each to
`trips:new?route=<uuid>` (`_trip_route_picker.html`, filled by
`trips_panel.js` from `routes:geojson`), and **Observations** starts a
report. Trips' + used to switch Saved to Routes, which confused people; the
picker keeps that only for a reader with no routes, whose one item is
`data-saved-go="routes"`. Places, Routes and Observations keep
their "Show on the map" switch.

- **Places** (`favourites:places`, `build_places`) lists the saved
  places for managing them: every region by name, the saved resorts under
  it, and the dropped pins with their height, pins outside every region
  under "Elsewhere". A region listed only because of a resort or a pin has
  no "…", since there is no region pin to share or delete. It was Today
  folded into Saved, with each region's danger and each resort's weather,
  until SNOW-1508 took them off: "It's for managing saved places, not
  viewing today" (Hugo, 15 Nov 2026). A row opens its place on the map's
  own day.
- **Routes**: a recorded route shows its date; a shared one says "Shared".
- **Trips** (`trips:panel_list`, `trips_panel.js`): upcoming soonest
  first, then past. An organiser's row has Share, Rename and Delete; a
  participant's row has no menu.
- **Observations**: the row's Delete sits behind a "…" alone, an exception
  to the one-bare-icon rule written in
  [`docs/design-system.md`](../design-system.md#interaction-principles).
- The Today alert dot moved to the Saved tab, and back to Today when the
  tab returned (below).

**Why.** On a phone the map's lists sat behind a column of roundels that
read as tools, not places, and the account behind an avatar most visitors
never open. The installed app is where people return daily; there the bar
gives the four things they come back for one fixed place under the thumb.
Hugo chose this set from three options on 8 Nov 2026
(the exploration is on the SNOW-1476 ticket).

The fourth tab was **You** at first: the account, Offline areas, Resorts,
Help and the legal links. On staging Hugo found it an odd selection of
"your data" — routes and observations were in Saved, Trips and Resorts in
You — and moved the avatar back to the header and Help into the bar, with
the map key in it (8 Nov 2026). A first Help panel of its own was rejected
the same day for the existing "?" menu: one help surface, not two. Trips
became a Saved tab in its own change (SNOW-1479).

Today went the same way (SNOW-1479): its regions and resorts were the
same places as Saved's pins seen for today, so a tab of its own split one
list in two. Places holds both, and the date row's sun still opens the
Today panel on the web. A separate "Offline areas" row
under Downloaded areas named the same thing twice, so the two became one
row.

**Today came back (15 Nov 2026).** SNOW-1497 made Today a page, `/today/`,
where every alert lands: each followed place's bulletin, today until
tomorrow's is out. Reached only from the avatar menu, Hugo found it too
hidden for an important feature, and put it back in the bar. The tab was a
link to that page, not the Today panel, which the sun roundel still opened
on the web; Saved → Places keeps the places. SNOW-1507 then opened the
page's cards over the map from the tab, as Saved opens, so moving between
Map, Today and Saved loads no page, and the sun opens the same card. The alert dot moved with it,
and since the tab leads to the page, opening the page now marks the
device's alerts seen; before, in the app, the dot on Saved cleared only if
the Today panel was reached by a back pill.

Installed-only, because a browser tab already has its own bottom chrome
and the site's header and footer, and because the change can be judged by
the people who installed it before it reaches everyone. Sheets over the map
rather than separate pages, because the map stays the app's home and the
existing sheets already hold the lists.

**Consequences.**

- The bar is gated in CSS alone. Tests parse `src/css/main.css` and
  `static/css/map.css` for the gate; no test can put a browser in
  standalone mode, so screenshots force it by stripping `display-mode`.
- A tab panel is a fourth panel kind beside the three in
  [`docs/design-system.md`](../design-system.md#map-panels-what-opened-it-decides-its-shape).
- [`account-area-navigation-lives-in-the-nav-menu`](account-area-navigation-lives-in-the-nav-menu.md)
  holds unchanged: the avatar menu is the account's navigation in this app
  as everywhere else.
- Phone browsers get the bar by subject, never this one, behind a flag
  ([`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md),
  SNOW-1768). Since then the gate is `<html data-app-bar>`, which a script in
  the head sets from `display-mode`, and the width.
