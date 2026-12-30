---
name: feature-flags
description: django-waffle — Flag/Switch inventory, waffle_flags.json, GRP_FLAG_<NAME> + GRP_ALPHA groups, waffle_switches.json, schedule_<job> switches
status: current
last-reviewed: 2026-12-28
---

# Feature flags (django-waffle)

Snowdesk uses [django-waffle](https://waffle.readthedocs.io/) for
feature flagging. A flag turns a code path on for a targeted slice of
users (you, every superuser, every authenticated user, a specific
group, a percentage of traffic, …) without a deploy. This is the
primary mechanism for previewing site-admin tooling and not-yet-public
features on the live site.

This doc is the operator's reference. The gate is checked **server-side**
in views and templates; we don't expose a `wafflejs` endpoint.

---

## When to reach for what

Waffle ships three primitives. Pick the smallest one that fits.

| Primitive | Use it for | Storage shape |
|-----------|-----------|---------------|
| **Flag**    | Per-request decisions that depend on _who_ is making the request — superusers, staff, named users, groups, percentages of traffic. | DB row, edited at `/admin/waffle/flag/`. |
| **Switch**  | Global on/off kill switches — same answer for every request, no targeting needed. ("Disable bulk email.") | DB row, edited at `/admin/waffle/switch/`. |
| **Sample**  | Random-percentage sampling — gives the same fixed probability of `True` for every request, used for load-shedding or canary rollouts that don't need to be sticky per user. | DB row, edited at `/admin/waffle/sample/`. |

If you're not sure: use a **Flag**. The other two are conveniences.

The `/admin/…` paths in this doc are the local and staging ones. On
production the admin is at the root of admin.snowdesk.info, so
`/admin/waffle/flag/` is `https://admin.snowdesk.info/waffle/flag/`
(SNOW-1612).

---

## Naming convention

* `snake_case`. Lowercase, underscores between words. The waffle admin
  is searchable by name; readable names beat clever ones.
* Broad over narrow. Prefer one flag that covers a feature surface
  (`sync_log`) over many sibling flags (`sync_log_panel`,
  `sync_log_help`) until you actually need different sub-scopes.
* No `SNOW-XX` in the name. Reference the ticket in the flag's `note`
  field in the manifest (it is copied to the DB row and is visible in
  the admin); the flag name lives forever and tickets get squash-merged
  out of git history.

---

## Current flag inventory

| Name | Targeting (default) | Gates | Introduced |
|------|---------------------|-------|------------|
| `sync_log` | `superusers=True` | The `/offline/` "Sync log" panel (SNOW-930 moved it off `/account/settings/`) (reads `window.pwaDb.getSyncLog()` via `static/js/sync_log.js`) and its matching `/help/` section. | SNOW-482. |
| `debug_log` | `groups=["GRP_DEBUG"]` | The on-device debug trace on every public page — the panel and the `static/js/debug_log.js` recorder behind it ([`debug-log.md`](debug-log.md)). | SNOW-812. |
| `what3words` | `superusers=True` (on for everyone in production since 2026-11-01) | A three word address rendered as `///filled.count.soap`: a trip's meeting point on the trip page and the public share page (`_trip_context` in `apps/trips/views.py`), a saved pin's address (`apps/favourites/views.py`), a field observation's owner-only address (`apps/observations/views.py`), and its matching `/help/` section. | SNOW-840. |
| `route_drawing` | `everyone=True` (on for everyone since the launch, 15 Nov 2026) | Drawing a route on the map (SNOW-1255–1260): the routes panel's "Draw on the map" CTA and its draw panel (`public/partials/_route_draw_surface.html`, `static/js/route_draw.js`), `routes:draw_preview`, `routes:create_drawn` and the row menu's Download GPX (`routes:gpx`). Also swisstopo's ski-touring routes layer — the layers menu's "Ski-touring routes" row, on by default from z10, and its zoom-control gate (`data-ski-routes-eligible`, `window.pwaSkiRoutes`). Also "Find a route" (SNOW-1278): the routes panel's add menu, a + beside its × (`_route_add_menu.html`), the SAC tours from z9, a tap on a line opening one (`_ski_tours_surface.html`, `static/js/ski_tours.js`), `/api/ski-tours.geojson`, SAC's summits and huts in the map's search (SNOW-1294, `data-ski-summits-url`, `/api/ski-summits.json`), `routes:ski_tour_feature` and `routes:ski_tour_save`. Also the wildlife rest zones layer (SNOW-1384): the layers menu's "Wildlife rest zones" row, off by default, drawn from z10 with its zoom-control gate, its sheet (`_rest_zones_surface.html`, `static/js/rest_zones.js`) and `/api/rest-zones.geojson`, which 404s outside the flag. Minting surfaces only: a saved drawn route reads everywhere regardless ([why](decisions/a-drawn-route-is-a-route.md)). | SNOW-1255. |
| `map_modes` | `everyone=True` (on for everyone since the launch, 15 Nov 2026) | The map's Conditions switch (SNOW-1586; the Conditions / Terrain toggle of SNOW-1394 until then): `#map-conditions-switch` right of the date stepper and the layers menu's Conditions group in `public/partials/_map_embed.html`, `static/js/map_mode_core.js` and `static/js/map_mode.js` (loaded only behind the flag, `data-map-modes-enabled` on `#map`), Conditions off holding the day's layers (the bulletins, problem terrain, weather, field observations and the season scrubber; since SNOW-1586 nothing holds Steep terrain, the SAC tours and summits or the rest zones), the same sheets with Conditions on or off (30 Nov 2026; SNOW-1422's Terrain Today row and its block on region taps are gone), and the `/help/` "The Conditions switch" topic (`map_modes_visible`), which is in the public MCP docs corpus since the launch. Read through `views.map_modes_enabled`, for signed-out requests too. Off, the date row is as before and a stored or linked `?mode=` is ignored ([why](decisions/the-map-has-a-dated-mode-and-a-terrain-mode.md)). | SNOW-1394. |
| `phone_tabs` | `superusers=True` | The installed phone app's bar by subject (SNOW-1754): `{% phone_tabs_on %}` in `public/base.html` picks `_phone_tabbar.html` over `_app_tabbar.html` and sets `data-phone-tabs` on `<html>`, which `phone_tabs_core.js` and the two stylesheets' gates read; `subject_tabs_enabled` in `apps/public/map_shared.py` (this flag or `desktop_tabs`) renders `_subject_surfaces.html` on `/map/` and help mode's five entries; `public/today.html` loads `today_to_map.js`, which sends an alert to the Avalanche panel (SNOW-1751). Nothing changes outside the installed app under 640px, unless `phone_tabs_browser` is on too. Three lookups on every page that draws the bar while its row says superusers (the flag, its users, its groups), one once it says everyone; waffle caches them. A rollout flag: open it to everyone, then remove it with the first bar ([decision](decisions/phones-get-one-bar-by-subject.md)) |
| `phone_tabs_browser` | `superusers=True` | The bar by subject in phone browsers, not the installed app alone (SNOW-1768): `phone_tabs_in_browser` in `apps/public/map_shared.py`, read by `{% phone_tabs_browser_on %}`, which writes `data-phone-tabs="browser"` on `<html>` and says "On a phone" in Help. Does nothing without `phone_tabs`. To try it signed out on staging, set both to everyone there. A rollout flag: open it after scenario P14j on real phones, then remove it ([decision](decisions/phones-get-one-bar-by-subject.md)) |
| `desktop_tabs` | `superusers=True` | The five subjects as a sidebar on the map from 640px (SNOW-1774): `desktop_tabs_enabled` in `apps/public/map_shared.py`, read by `{% desktop_tabs_on %}`, which writes `data-side-nav` on `<html>` on `/map/` alone. Needs neither phone flag. The walkthrough and Help follow it (SNOW-1775, `{% panels_on %}`). Superusers until Hugo has tried it on staging; then everyone. See [`decisions/one-navigation-laid-out-by-css.md`](decisions/one-navigation-laid-out-by-css.md). |
| `map_3d` | `everyone=True` (on for everyone in production since 2026-11-07, v67, with the "3D is experimental" banner, SNOW-1470; signed-out readers too since the launch, 15 Nov 2026) | `/map/`'s 3D view (SNOW-1449), on its own since SNOW-1451 (a reader without `map_modes` gets 3D on the map's one dated view): `map_3d_view_enabled` in `apps/public/map_shared.py`, read for signed-out requests too since the launch, renders `#map-view-toggle` and the 3D scripts; the home page's 3D card and `/offline/`'s elevation template read it too (the nav's 3D specs and their `{% map_3d_view_enabled %}` tag were retired on 2 Dec 2026). Outside it `/map/` ignores `?view=3d` and opens flat, so a signed-out visitor following a 3D link sees the flat map, except a route's `/routes/s/<token>/3d/`, which seats a 3D grant that opens 3D for anyone while its sharer is inside the flag and the share is claimable (SNOW-1469, `apps/routes/services/map_3d_grant.py`). SNOW-1450 retired the `/map/3d/` sandbox it first gated (now a redirect to `/map/?view=3d`) and its `Map3dShare` way past the flag ([why](decisions/a-3d-map-is-maplibre-terrain.md)). | SNOW-1438; SNOW-1451 opens 3D to everyone. |
| `map_beyond_switzerland_contours` | `everyone=True` (on for everyone from the start) | The one kill switch left on the winter map past the Swiss border (SNOW-1460, which has no flag of its own since SNOW-1615): the contour lines traced on the device there (SNOW-1533), should they make panning and zooming too slow in practice. Read through `map_beyond_switzerland_contours_enabled` in `apps/public/map_shared.py` on `/map/` and the GPX Explorer's pages, one lookup each (`map` 13 → 14 in `perf/query_counts.txt` when it was added). On, `#map` names `data-contour-worker-url` and `data-contour-core-url`; off, it names neither, so `map_beyond_switzerland.js` registers no `dem-contours://` protocol and `plan(style, {contours: false})` adds no contour source or layers. The rest of the map past the border is unchanged. | SNOW-1533. |
| `suunto_route_sync` | `superusers=True` | Sending a route to a Suunto watch (SNOW-1535): the route row menu's Send to Suunto / Connect Suunto item (`suunto_send_enabled` from `_route_row_menu_context` in `apps/routes/views.py`), the Connected devices group on `/account/settings/` (`devices_context` in `apps/suunto/views.py`) and every `/suunto/` endpoint — connect, callback, disconnect, send — which answer 404 outside it. Read through `suunto_enabled` in `apps/suunto/services.py`. Separate from `route_drawing`, which still gates Download GPX alone. Superusers only until the Suunto partner credentials are live; an environment without the `SUUNTO_*` settings stays dark ([why](decisions/suunto-tokens-are-stored-encrypted-in-their-own-app.md)). | SNOW-1535. |
| `suunto_workout_import` | `superusers=True` | Bringing Suunto workouts in as recorded trips (SNOW-1652): the "Import new trips" switch on `/account/settings/` (`suunto_import_offered` from `devices_context`, read through `workout_import_enabled` in `apps/suunto/services.py`) and `suunto:import_toggle`, which answers 404 outside it. Also "Import old trips" (SNOW-1670): its row under the switch, and `suunto:older`, `suunto:older_page` and `suunto:older_import`, which answer 404 outside it; a chosen import's task checks the flag for the reader too. Needs `suunto_route_sync` too, since the switch sits on the Suunto row. The import task and the daily `import_suunto_workouts` catch-up check the flag for the connection's user (`flag_on_for` in `apps/suunto/workout_import.py`), so a user outside it gets nothing even with `import_enabled` set. The webhook `suunto:webhook` is not gated: it answers Suunto 200 and drops the notification. Separate from `suunto_route_sync` so Send to Suunto can open without the import ([why](decisions/suunto-workouts-arrive-by-webhook-with-a-daily-catch-up.md)). | SNOW-1652; SNOW-1670. |
| `weather_page` | `staff=True` | The weather page at `/weather/` for anyone who is not staff (SNOW-1707): the page and its `hours.json` and `wind.json`, through `_require_access` in `apps/weather_site/views.py`, which answers 404 outside the flag. Staff always see it, flag or not. "Forecast from", stepping back through earlier runs (`?run=` and the run arrows), stays staff-only whatever the flag says. Starts on for staff only; widen it in the admin to open the page. A place's forecast at `/weather/<id>/` is not gated. Read for signed-out requests too, one lookup per non-staff request ([why](decisions/the-weather-site-is-a-host-routed-app.md)). | SNOW-1707. |
| `bulletin_alerts` | `everyone=True` (on for everyone since the launch, 15 Nov 2026) | Bulletin alerts (SNOW-937): the Alerts group on `/account/settings/` and its endpoints (`apps/accounts/alert_views.py`), a region's alert switch and "since the day before" strip (`apps/public/bulletin_panels.py`), `favourites:region_alerts` and the `/alerts/<date>/` landing page. Alerts need an account, so a signed-out request still short-circuits before waffle. The send command reads `Account.notify_when`, not the flag. | SNOW-937. |

**Every rollout flag opened at the launch.** On 15 Nov 2026 Hugo opened every feature to every reader, signed in or not: `route_drawing`, `map_modes`, `map_3d`, `map_beyond_switzerland` and `bulletin_alerts`. The anonymous guards on the first four are gone, the manifest creates them with `everyone=True`, and each is now a kill switch rather than an audience. The price is one waffle lookup per flag on an anonymous page that reads it (`home` 4 → 5, `map` 9 → 13, `bulletin_historic` 12 → 13 in `perf/query_counts.txt`), which is the `download_sync` trade below. It is paid for the launch week only: as the `bulletin_alerts` note always said, a gate that has held at 100% for a week is removed, and with it the cost. `map_beyond_switzerland` was the first to go (SNOW-1615, 3 Dec 2026): the winter map past the border is permanent, the manifest no longer lists the flag, so `sync_waffle_flags --commit` deletes its row and its `GRP_FLAG_MAP_BEYOND_SWITZERLAND` group on the next deploy, and `home` and `map` each read one flag fewer (8 → 7 and 14 → 13). Its contour lines keep their kill switch, `map_beyond_switzerland_contours`. `sync_log` and `debug_log` are staff diagnostics and stay targeted.

**`what3words` is on in production, and kept as a kill switch.** Since
1 November 2026 it is on for everyone there, set in the admin; the
manifest's `superusers=True` is only the default a new environment is
created with, so one without a `WHAT3WORDS_API_KEY` stays dark until
someone turns it on. `convert-to-3wa` needs a paid plan (Basic covers it,
unmetered — [the written confirmation](decisions/what3words-addresses-are-stored-indefinitely.md));
production runs on the current key while Hugo is the only user, and moves
to Basic when a second user arrives.

The flag stays because it is the way to switch the feature off without a
deploy if what3words misbehaves — an outage, a revoked key, a change of
terms. Turning it off degrades rather than breaks: it gates an outbound
HTTP call, so it is read in the view, and off means no call and no query.
The trip page, the share page and the trips list show the meeting point's
coordinates, a saved pin shows no address, and the meeting picker's live
lookup (`trips:what3words`) answers 404, which the picker treats as no
address. Stored addresses are kept, so turning it back on restores them
without a single conversion. The same fallback already covers the flag
being on with no key or a failing API: `convert_to_3wa` never raises, and
an empty key makes no request. It is read on the trip, favourite and
observation surfaces and never on the homepage or the map page, so the
`download_sync` cost argument below does not apply to it.

**The first two flags are the same shape.** `sync_log` is not a
rollout gate waiting to be opened: it is a per-user diagnostic toggle. The
panel prints a device's recent real server round-trips, which is a
debugging read-out rather than a product surface, and the `Users` M2M is
the point — inviting one reporter to turn it on while chasing a sync
complaint, then turning it off again, is a thing an admin does repeatedly
and a permission check cannot express. Every other gate this project has
had was either a rollout gate that eventually opened to everyone, or a
permanent audience restriction better written as an ordinary Django check.

**A rollout flag has a price, and it is not always worth paying.** SNOW-749
wrote a `download_sync` flag, carried it through review, and deleted it
before merge. The gate it protected sits in `_downloads_context`, which
runs on the homepage — the site's most-requested page — and the flag read
took it from 5 queries to 8. Caching does not buy that back: waffle reads
through Django's `default` cache, which in production is `DatabaseCache`
against the `django_cache` table, so a warm cache trades three model
queries for a cache-table one rather than for none. Hugo's call was that a
permanent per-request cost on that page was the wrong price for a kill
switch nobody intended to pull, and the feature shipped unconditionally.

**`debug_log` (SNOW-812) is the same trade, and it took two goes to
pay it.** It gates a surface on `base.html`, so it is read on the homepage
too — and the first draft cost exactly what `download_sync` did:
`monitor_query_counts` caught `home` at 5 → 8 and `bulletin_historic` at
7 → 10.

Two guards bring it back to zero for the traffic that matters, and both
are load-bearing:

* **Lazy.** The context processor returns a `SimpleLazyObject`, so the flag
  is evaluated only when a template actually reads it. The JSON API
  endpoints that render a partial into `{"html": ...}` — `region_summary`
  and its siblings — and every HTMX fragment therefore pay **nothing**.
  `test_region_summary_query_count` is what caught that half: it went
  2 → 3 on the eager version.
* **Anonymous short-circuit.** `request.user.is_authenticated` is evaluated
  first, so a visitor with no session never reaches waffle at all. This is
  the guard that fixed the 5 → 8. Note what did **not** work: measuring on a
  warm waffle cache and concluding the cost was zero. Waffle's cache is
  cold on the first request a process serves, and in production it is
  `DatabaseCache` — a warm cache trades three model queries for a
  cache-table one, not for none, exactly as the `download_sync` paragraph
  above already said.

A **signed-in** request pays one extra query, the `auth_user_groups` join a
group-scoped flag needs and that nothing caches.

Both numbers are pinned —
`tests/public/test_debug_log_panel.py::test_anonymous_visitors_pay_no_query_for_the_gate`
(deliberately *without* warming the cache, since warming it is what hid the
regression) and `::test_signed_in_cost_is_one_query`.

**The short-circuit has a stated cost.** It reads the flag as "never active
for an anonymous request", which holds for group scoping but not for an
`everyone = Yes` set in the admin. That combination is deliberately
unsupported for this flag — turning it on for everyone would ship a debug
panel to every visitor — and
`::test_everyone_yes_does_not_reach_an_anonymous_visitor` pins it so it
stays a contract rather than a surprise. A future flag that genuinely needs
to reach anonymous traffic must not copy this processor's short-circuit.

The general form: **a flag on a hot path is not free, and "we can always
turn it off" is worth costing before it is assumed.** Reverting an
un-flagged feature is a deploy, which this project can do in minutes.

**A flag can also be the wrong SHAPE for a feature, not just the wrong
price.** SNOW-764 shipped route sharing behind a `route_sharing` flag
targeted at `superusers=True`, and the feature could not work under its own
targeting. The flag was read on the RECIPIENT's path as well as the
sharer's, and a recipient is by definition somebody else — usually
anonymous — so following a link a superuser had just minted raised
`Http404`. The tests missed it because `override_flag` flips a flag
globally for the whole test, which puts the sharer and the recipient on the
same side of a gate whose entire problem was that they are on opposite
sides of it. The flag was removed and sharing ships on.

The rule that came out of it: **a flag targeted at an audience cannot gate
a surface whose whole purpose is to be reached from outside that
audience.** Where a feature's value passes between two principals, either
both are inside the rollout or the flag sits on the minting half alone —
and a test that flips one flag for both principals can never tell you which
of those you built.

The saved-map-pin favourites feature (SNOW-413), the field-report button
and submission endpoints (SNOW-324), the "Community reports" read overlay
(SNOW-419), and the `/observations/` page (SNOW-476) were all pre-launch
flags — removed once the features reached general availability (SNOW-520).
SNOW-724 removed four more the same way: the map's Weather overlay
(`weather_layer`, SNOW-573 — the overlay itself went in SNOW-762), the GPX
routes panel and its map layer
(`routes`, SNOW-686/687), the swisstopo slope-angle raster (`slope_layer`,
SNOW-691) and the in-map resort editor (`edit_map`, SNOW-86). All of them
remain gated by ordinary auth/ownership checks where they need to be — the
resort editor is now `request.user.is_superuser`, which is exactly the
audience its flag shipped with — just not by a waffle flag.

The slope-angle raster kept a kill switch, `settings.SLOPE_TILE_URL`,
until SNOW-1073 removed the raster and the setting. The slope layer is the
terrain filter's "By slope" mode now, and its switch is the
filter's: `settings.TERRAIN_CLASS_TILE_URL`, empty by default. Clearing it
on Render removes the filter's row, sheet, legend section and CSP
entry — and the slope layer with them — on a restart rather than a
deploy.

The resort page's field-observations panel is point-local, scoped to the
configurable `FIELD_OBSERVATION_RADIUS_KM` setting (default 10 km) around
the resort's own coordinates, with a region-wide fallback for resorts
missing coordinates (SNOW-508).

Keep this table up to date as new flags land. The **source of truth for
which flags exist** is `apps/core/fixtures/waffle_flags.json` (SNOW-502) — the
`sync_waffle_flags` management command reconciles the DB to that manifest
on every deploy; this table is the human-readable summary of the same set.

**Adding a flag means adding a manifest entry — nothing else.** Never seed
a `waffle.Flag` row from a data migration. `sync_waffle_flags` runs on
every deploy and deletes any DB row the manifest does not name, so a
migration-seeded flag is created and then destroyed in the same build, and
the feature it gates goes dark with `WAFFLE_FLAG_DEFAULT = False`. SNOW-685
did exactly this and the routes feature was invisible on staging until the
manifest entry landed. Six seeding migrations predate the manifest
(`regions/0002`, `favourites/0002`, `accounts/0008`, `observations/0002`,
`0006` and `0008`); SNOW-724 emptied their bodies to no-ops and kept the
nodes, so migration history still applies on deployed databases but there
is no live example of the pattern left to copy.

### Manifest keys

A manifest entry is `name` + `note` (both required) plus any of waffle's
scalar targeting fields — `superusers`, `staff`, `authenticated`,
`everyone`, `percent`, `testing`, `rollout` — and `groups`. Anything else
is rejected as an unknown key, which is what catches the singular typo
(`"superuser"`).

Every one of those is a **create-default**: `sync_waffle_flags` reconciles
by create + delete only and never edits an existing row, so changing a
value in the manifest does not re-target a flag that already exists. That
is deliberate — it is what lets an operator tune targeting in the admin
without a deploy undoing it. To re-scope a live flag, change it in the
admin, or delete and recreate it.

**`groups` (SNOW-812) is the one key that is not a create-default.**
`Flag.groups` is a ManyToMany, so it cannot be passed to
`Flag.objects.create()`; the command applies it with `.set()` after the
row exists. Two consequences worth knowing:

* A named group that does not exist yet is **created empty**. A flag
  scoped to a missing group matches nobody and reports nothing — the exact
  silent failure the manifest exists to remove — so the command leaves an
  operator one visible step (add people to the group in the admin) rather
  than a dark feature and no error.
* `"groups": "GRP_DEBUG"` — a bare string rather than a list — is rejected
  outright. Iterating it would create ten single-letter groups.
* A `GRP_FLAG_*` name in `groups` is rejected too — those groups belong to
  the command (below).

### Every flag has its own group, and GRP_ALPHA

The manifest never names these; `sync_waffle_flags --commit` scopes every
flag to two groups regardless:

| Group | Who is in it | Lifetime |
|-------|--------------|----------|
| `GRP_FLAG_<NAME>` (`debug_log` → `GRP_FLAG_DEBUG_LOG`) | Whoever should have this one flag on | Created with the flag, **deleted with it** — so are its memberships. Any `GRP_FLAG_*` group no manifest flag owns (a flag deleted by hand in the admin) is deleted too. |
| `GRP_ALPHA` | The alpha testers — everything turned on | Created once, never deleted. |

So **turning a flag on for one person is adding them to its
`GRP_FLAG_*` group** in `/admin/auth/group/` (or on the user's page);
turning everything on for them is adding them to `GRP_ALPHA`. Waffle ORs
its rules, so this sits beside the flag's other targeting (`superusers`,
a named group such as `GRP_DEBUG`, …) and never narrows it.

This is the one write the command makes to a flag that already exists:
a flag lacking either default group is given it. It is **add-only** —
nothing an operator scoped in the admin is removed — so the
"create-default" rule above still holds for everything else. Both helpers
live in `apps/core/services/waffle_sync.py` (`flag_group_name`,
`default_groups`, `ALPHA_GROUP`).

---

## Switches and their manifest

Switches are declared in `apps/core/fixtures/waffle_switches.json`, the
counterpart of the flag manifest: `{"switches": [{"name", "note",
"active"}]}`. `sync_waffle_switches --commit` runs in `build.sh` after
`sync_waffle_flags` and reconciles the same way, create + delete only. A
missing switch is created in its manifest `active` state, one the manifest
drops is deleted, and an existing one is never edited, so an operator's
change survives deploys (SNOW-1201).

The first switches belong to the scheduled jobs: every job in
[`schedule.py`](../schedule.py) checks `schedule_<job id>` (for example
`schedule_fetch_bulletins`) when it fires. Turn it off at
`/admin/waffle/switch/` to skip that job's runs from the next firing; turn
it back on to resume. No deploy and no worker restart. A new job needs its
entry in the manifest, or `tests/test_schedule.py` fails. A job whose switch
row is missing runs and logs a warning.

---

## How to toggle a flag on the live site

1. Log in to the admin as a Django superuser: `https://admin.snowdesk.info/`
   on production, `/admin/` elsewhere.
2. Open `waffle/flag/` under it (`/admin/waffle/flag/` locally).
3. Click the flag.
4. Pick one or more targeting rules:
   * **Superusers** — every superuser. Simplest "just for me" knob.
   * **Staff** — every staff user.
   * **Authenticated** — every logged-in user.
   * **Users** (M2M) — list specific Django users. Use this to invite a
     non-superuser teammate to a feature.
   * **Groups** (M2M) — every member of a Django auth Group.
   * **Percent** — a sticky-per-request percentage (waffle stores a
     cookie so the same visitor sees the same answer across requests).
   * **Everyone** — three-state. `Yes` overrides every other rule and
     turns the flag on for **all** requests. `No` is the kill switch:
     overrides every rule and turns the flag off for everybody. `Unknown`
     (the default) means "fall through to the rules above."
5. Save.

The change takes effect on the next request — there's no cache to bust.

> **Killing a feature live** — set `Everyone = No` rather than untiking
> `Superusers`. It's a single, reversible knob and reads as
> "intentional kill" in the admin's audit log.

---

## How to add a new flag

1. **Pick a name** following the convention above.
2. **Add an entry** to `apps/core/fixtures/waffle_flags.json` (SNOW-502):

   ```json
   {
     "name": "your_flag_name",
     "note": "Short prose describing what the flag gates and the SNOW ticket.",
     "superusers": true
   }
   ```

   `name` and `note` are required; the rest of the ``Flag`` create-time
   defaults (`staff`, `authenticated`, `everyone`, `percent`, `testing`,
   `rollout`) are optional — omit a key to fall back to the `Flag` model's
   own default. An unrecognised key (e.g. a `superuser` typo) fails the
   next `sync_waffle_flags` run rather than being silently ignored. The
   next deploy's `sync_waffle_flags --commit` (run from `build.sh`) creates
   the row; re-running against a DB that already has it is a no-op —
   an operator tweaking the flag's targeting in the admin afterwards is
   never clobbered, because the command only creates and deletes, never
   edits an existing row in place.

3. **Gate the code path.** Server-side flag check:

   ```python
   import waffle

   if waffle.flag_is_active(request, "your_flag_name"):
       ...
   ```

   In a template:

   ```django
   {% load waffle_tags %}
   {% flag "your_flag_name" %}
       ...gated markup...
   {% endflag %}
   ```

4. **Test both states.** Use the `override_flag` testutil rather than
   the `WAFFLE_FLAG_DEFAULT` setting:

   ```python
   from waffle.testutils import override_flag

   @override_flag("your_flag_name", active=True)
   def test_feature_is_visible_when_flag_on(client): ...

   @override_flag("your_flag_name", active=False)
   def test_feature_is_404_when_flag_off(client): ...
   ```

   `override_flag` works as both a method decorator and a class
   decorator; class-level decoration is cleanest when every test in a
   class needs the same flag state. See `tests/public/test_help.py` for
   an example of both states asserted side by side.

5. **Add a row** to the inventory table above.

6. **Update `AGENTS.md`** if the flag is the gate for a major feature
   surface — the feature-specific reference table should mention it.

---

## How to remove a flag

1. **Remove the manifest entry** from `apps/core/fixtures/waffle_flags.json`.
2. **Strip every `{% flag %}` / `flag_is_active()` call site** that gates
   on the flag, in the **same commit** — a leftover call site fails
   closed (`WAFFLE_FLAG_DEFAULT = False`) once the row is gone, which
   silently disables the feature rather than raising an error, so don't
   rely on that as a substitute for removing the call site.
3. **Replace each flag-off assertion**, don't delete it. A flag comes out
   because the answer is now fixed, so every test that pinned the off
   state has a successor: 404-while-inactive becomes 200-for-anonymous, or
   404-for-a-non-superuser. Deleting them loses the coverage the flag was
   standing in for.
4. Ship it. The next deploy's `sync_waffle_flags --commit` deletes the
   `Flag` row — the DB is reconciled to the manifest by create + delete,
   so an entry no longer in the manifest is removed automatically with
   no separate cleanup step. Its `GRP_FLAG_<NAME>` group goes with it,
   memberships included.

Worked example: SNOW-724, which removed four at once. Its one caveat is
that a **feature's** removal is not a flag's removal — if the gate is
permanent (an admin tool, say) write the Django check that expresses it
rather than leaving a flag standing in for a permission.

---

## The guard: names in the manifest match names in the code

`tests/core/services/test_waffle_manifest_call_sites.py` sweeps `apps/`,
`config/` and `templates/` for literal `flag_is_active(...)` calls and
`{% flag %}` tags, and asserts that set matches the manifest's names in
**both** directions:

* a **name in code that the manifest omits** is a permanently-closed gate.
  `WAFFLE_FLAG_DEFAULT = False` means the lookup answers `False` instead of
  raising, so the feature is dark on every environment and nothing fails;
* a **manifest name no call site reads** is a row created on every deploy
  to gate nothing — a rename that landed on one side, or a removal that
  stopped halfway.

It exists because both halves have shipped. SNOW-685 added a `routes` call
site whose flag was seeded by a migration and missing from the manifest,
and the feature was invisible on staging until the entry landed. SNOW-724
removed four flags and missed one call site — a context processor that
arrived from a concurrent merge — which would have dropped the Routes entry
from every signed-in user's nav, silently. The guard catches both.

Only **literal** names are visible to it. A call site that builds its name
dynamically would need the check to execute the code rather than read it;
there are none today, and a third test pins the sweep against a call site
known to exist so a drifted regex fails loudly instead of passing
vacuously.

---

## Local-development shortcut: `?dwf_<flag>=…`

`config/settings/development.py` enables `WAFFLE_OVERRIDE = True`,
which lets you force a flag's value for the current request via
querystring:

* `https://localhost:8000/offline/?dwf_sync_log=1` — flag
  forced **on** for this request, regardless of the DB row.
* `…&dwf_sync_log=0` — forced **off**.

Production deliberately omits this — an externally toggleable override
would defeat the point of the gate.

---

## Settings reference

| Setting | Where | Value | Why |
|---------|-------|-------|-----|
| `WAFFLE_FLAG_DEFAULT` | `base.py` | `False` | A flag with no DB row evaluates **off**. Typos in `flag_is_active(...)` calls fail closed instead of silently exposing the gated path. |
| `WAFFLE_CREATE_MISSING_FLAGS` | `base.py` | `False` | Looking up an unknown flag must not auto-create it. Flag rows are intentional config; we want them to land via migration / admin so reviewers see them in the diff. |
| `WAFFLE_OVERRIDE` | `development.py` only | `True` | Enables the `?dwf_<flag>=…` querystring override. Off everywhere else. |
| `waffle.middleware.WaffleMiddleware` | `MIDDLEWARE` (after `AuthenticationMiddleware`) | — | Required by waffle to attach `request.waffles` and pick up `request.user` for per-user targeting. |
| `"waffle"` | `INSTALLED_APPS` | — | Provides the `Flag` / `Switch` / `Sample` models, admin, template tags, and `flag_is_active` API. |

---

## Why no `wafflejs` endpoint?

`waffle.urls` exposes a `/wafflejs/` view that emits the current user's
flag values as a tiny JS module so client-side code can branch on them.
We haven't mounted it yet — every gated feature so far is a
server-rendered page or a JSON endpoint, both of which check the flag
on the server.

If a future feature needs JS-side flag checks, mount waffle's URL conf
in `config/urls.py`:

```python
path("waffle/", include("waffle.urls")),
```

…and load `<script src="{% url 'wafflejs' %}"></script>` from the
relevant template.
