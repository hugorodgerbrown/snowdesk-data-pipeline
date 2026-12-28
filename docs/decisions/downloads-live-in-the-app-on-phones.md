---
name: downloads-live-in-the-app-on-phones
description: Area downloads app-only on phones — install card instead, Safari 7-day storage eviction, downloadsNeedApp
status: current
last-reviewed: 2026-11-29
---

# Area downloads live in the app on phones

**Decision.** On a phone, a new area download needs the installed app. In a
phone browser, a region's Download, a framed area's or drop zone's confirm,
and "Download here" in Manage downloads open the "Install Snowdesk" card
and start nothing. That holds on every tap, signed in or not. Desktop
browsers and the installed app download as before. An area a phone browser
already holds stays, and can still be refreshed or repaired.

**Why.** Safari deletes a site's script-writable storage (IndexedDB, Cache
Storage) once the site goes 7 days without a visit, and Home Screen apps
are exempt. A reader who downloads a route in the browser a week before a
trip can find it gone on the hill, which is the one place an offline map
matters. Before this decision the install copy was forbidden from saying
downloads last longer in the app, because downloads were offered in the
browser too. Making them app-only on phones turns that rule round: the card
can say "Works offline", and it is true. Hugo chose all phones rather than
iPhone only, so the rule is one rule (SNOW-1589).

**The card says so** (SNOW-1767). Opened by a tap on Download it starts with
"Downloads need the installed app.", and tells a guest an account is needed
too, so nobody installs and then meets a second wall.

**Consequences.**

- `downloadsNeedApp(env)` in `static/js/pwa_install_core.js` is the gate:
  a phone width in the browser. `window.pwaInstall.downloadsNeedApp()`
  exposes it to the download modules.
- `startRegionDownload` and `restoreArea` refuse with `reason: 'app'`, and
  Manage downloads stays silent for it, as it does for `'signin'`.
- The `download` install moment skips the usual eligibility (second visit,
  once per visit, signed in): it is the reader's own tap, so it always
  answers.
- The gate is the width, not the OS. A tablet-width browser still
  downloads, as the install card is never offered there.
- Undo is a one-line change in `momentAllowed` and `downloadsNeedApp`;
  nothing on the server or in storage depends on it.
