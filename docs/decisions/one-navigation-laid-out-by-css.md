---
name: one-navigation-laid-out-by-css
description: Map sidebar on tablets and desktops (map_page, data-side-nav, data-subject-nav, side_nav.js), one bar element at every width
status: current
last-reviewed: 2026-12-30
---

# One navigation, laid out by CSS

**Decision.** The map from 640px has the phone's five subjects as a sidebar: Avalanche, Weather, Terrain, Routes,
Saved, then Help and the header's own menus (SNOW-1774). It is the phone's bar
and the phone's panels: the same elements, the same scripts, the same switches.
Hugo, 30 Dec 2026: "ensure we are reusing code as much as possible - ideally
it's the same on all viewports, with CSS managing the layout."

- **One attribute says the panels are in use.** `<html data-subject-nav>` is
  there on every phone, and from 640px where `<html data-side-nav>` is, which
  is the map (`{% map_page %}`). `base.html`'s head script sets it before the first
  paint and as the width crosses 640px. The stylesheets read it. A media query
  says only where a thing stands.
- **What the panels replaced is gone** (SNOW-1779): the Saved rail, the sun
  and its Today card, the Conditions switch, help mode and the old map tour.
  They were hidden by CSS while the flags lasted. A Layers row that a panel's
  switch presses stays in the page, as its layer's one owner of state, and is
  never drawn (`data-panel-owned`).
- **`onPhone()` is the narrower question**: the panels are in use and the
  screen is a phone's. Ask it only for what is about a phone: Android's Back,
  sending `/today/` on to the map.
- **One walkthrough** (SNOW-1775). The phone's eight steps, from the same list,
  with the sidebar as the first one's target. It opens by itself once per
  device, for a reader who knew the desktop map as it was too, and stays open
  from the bar to the sidebar. Its card stands beside the sidebar or the panel
  where there is room.
- **Help gives one way** (`help/_direction.html`). While the flags lasted it
  gave two, with a lead-in for each kind of screen (SNOW-1775); every screen
  has the panels since SNOW-1778, and the Conditions topic went with the
  switch it described.
- **One element.** `_phone_tabbar.html` stands in the header, between the
  wordmark and the controls. A phone fixes it to the foot of the screen. On
  the map from 640px the header is the column and the tabs are rows in it, so
  the keyboard meets them in the order they are drawn.
- **72px of icons, or 224px with names** from 1024px. The fold is the
  reader's, kept on the device (`snowdesk.side_nav`, `static/js/side_nav.js`).
  A folded row's tooltip is its label, restyled, "layers on" included. Its
  tooltip goes while its panel is open, which it would cover. Folding changes
  the width alone: every icon stands at the same point folded or not, so the
  fold button is a row at the foot, not a chevron beside the wordmark, and the
  network, account and admin buttons are stacked with names beside them (Hugo,
  30 Dec 2026).
- **The date is at the top, then search** (Hugo, 30 Dec 2026), as on a phone:
  the day a panel shows is set right above it. It is the phone's own move of
  the control (`map_calendar.js`). The season's timeline stays at the foot.
- **A panel hangs from that row at the map's left edge**, 400px like a region's
  sheet. Closing it brings back what it covered. An open route's card and
  leader are hidden while a panel or a Saved list is up, by CSS, and the line
  stays on the map.
- **Display settings stands where its panel stood.** The Layers menu opened
  from a panel takes the panel's place (`[data-from-panel]`), not the right
  edge its own roundel opens it at.
- **The sidebar is the map's.** Every other page keeps its header. The intro
  covers the sidebar, and Full map hides it.

**Why.** Two navigations over one map meant two answers to where a layer is
turned on, and every change to a panel had to be thought through twice.

**Consequences.**

- The names `phone_tabs*.js` and `_phone_tab*.html` are older than this.
- `data-wide-only` marks the "?" menu's 3D test, which a phone leaves out.

**Rejected.**

- **A sidebar component of its own**, with its markup and its script. It would
  be the phone's bar again, drifting.
- **The date at the foot**, beside the timeline, as it stands without the
  sidebar. It put the day furthest from the panel it changes.
- **Narrower panels** (334px, the first drawing). A panel and the region sheet
  it covers would have had different edges.
