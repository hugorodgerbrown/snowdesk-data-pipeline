---
name: site-structure
description: Public route map — two documents (bulletin, /weather/<short_id>/), the map, /resorts/ and /resorts/<slug>/; SNOW-795 redirects; partials
status: current
last-reviewed: 2026-12-23
---

# Snowdesk site structure

The public URL surface, as routed. Route tables live in
[`config/urls.py`](../config/urls.py) (project level) and
[`apps/public/urls.py`](../apps/public/urls.py),
[`apps/accounts/urls.py`](../apps/accounts/urls.py),
[`apps/favourites/urls.py`](../apps/favourites/urls.py),
[`apps/observations/urls.py`](../apps/observations/urls.py),
[`apps/routes/urls.py`](../apps/routes/urls.py),
[`apps/trips/urls.py`](../apps/trips/urls.py),
[`apps/downloads/urls.py`](../apps/downloads/urls.py),
[`apps/public/api_urls.py`](../apps/public/api_urls.py) and
[`apps/mcp_server/urls.py`](../apps/mcp_server/urls.py) — this page is the
map of them, not a second source of truth.

**Two documents and a map** (SNOW-795,
[`docs/decisions/two-documents-and-a-map.md`](decisions/two-documents-and-a-map.md)).
Snowdesk has two document pages — the bulletin at
`/<region_id>/<slug>/<date>/` and the weather page at `/weather/<short_id>/`
— and one application, the map at `/map/`. `/` is a homepage that describes Snowdesk and links into the map ([`the-homepage-is-not-the-map`](decisions/the-homepage-is-not-the-map.md)). Everything else a visitor might
read at length lives on the map as a layer, a pin or a sheet, and the
routes that used to render those things as pages are permanent redirects
into the map (`?panel=favourites|routes|reports` opens a sheet,
`?resort=<slug>` flies to a resort, `?weather=<short_id>` opens a weather point, SNOW-1603). `/resorts/<slug>/` survives as a
search landing page that answers the query — today's danger, read from the
bulletin's own render model ([`a-resort-page-answers-the-query`](decisions/a-resort-page-answers-the-query.md),
SNOW-1124) — and routes to the two documents, and
`/account/settings/` because account mechanics are not map objects, and
`/offline/` — public since SNOW-930 — because what this device has saved
is not one either, and is most worth reading when signed out.
Identifiers follow [`no-integer-pks-in-urls`](decisions/no-integer-pks-in-urls.md):
no sequential primary key appears in a URL or a public feed.

## Route ordering constraint

`apps.public.urls` is included at the project root (`""`), and its last three
patterns match `<region_id:region_id>/…`. That generic pattern would swallow
any single-segment path registered after it, so **every literal public route
must be registered before it**. The `/map/` route and the `partials/…`
prefixes depend on this ordering — don't reorder
(see [`docs/calendar.md`](calendar.md) and [`docs/map-and-api.md`](map-and-api.md)).

## Full-page routes

| Route | View | Notes |
|-------|------|-------|
| `/` | `public.views.home` | **The homepage.** The headline, then the daily read — "Across the Alps today", what moved since yesterday per country, from `RegionDayRating` and the stored bulletin states, cached 15 minutes and absent on a day nothing is rated (SNOW-1357, `apps/public/daily_read.py`) — then four cards (conditions, route planning, weather, trips) each with a screenshot, the authority caveat and one button into `/map/`. Loads no map JavaScript. Below 768 px it is the map's first-launch intro and nothing else — no nav, footer or other section: the eight picture cards, plain Show me links, Get started into `/map/` and a Sign in (or Account) pill (SNOW-1730, `_map_intro.html` in page mode, [why](decisions/a-first-launch-shows-what-snowdesk-does.md)); the page metadata is the same at every width. A request carrying any parameter other than attribution (`utm_*`, `ref`, …) is a map link from before the move and 301s to `/map/` with the query string intact. |
| `/map/` | `map.views.map_page` | **The interactive map** — the app, and the manifest's `start_url`. Nothing over it on load, except the first-launch intro (`#map-intro`, SNOW-1729) on the installed app's first open on a phone or tablet; "?" → "Where to start" and `?intro` open it. CH-4115 (Martigny/Verbier) is pre-selected so the readout chip and breadcrumb are correct on first paint (SNOW-342). `?edit=resorts` / `?edit=locations` open the editors for a superuser (SNOW-74/86/724/755). |
| `/<region_id>/` | `bulletin_detail` | Today's bulletin for a region, never redirecting away. |
| `/<region_id>/<slug>/` | `bulletin_detail` | Slugged form, the canonical shareable URL. |
| `/<region_id>/<slug>/<date_str>/` | `bulletin_detail` | A specific day. Past days are immutable. |
| `/weather/<short_id>/` | `location_weather` | **Document two**: one location, one day (SNOW-761/789). `?date=` picks the row inside the page; the bare URL is canonical for today, the dated one for a past day (SNOW-799). Keyed on `Location.short_id` — eleven opaque characters, never the pk (SNOW-797); `/weather/<int>/` 301s. |
| `/resorts/` | `resorts_index` | **The resorts index** (SNOW-1150) — a public reference index for a search term, not a saved-thing list ([why](decisions/two-documents-and-a-map.md)). Today's conditions board: the CORE resorts grouped by today's `RegionDayRating.max_rating` (one query, `source_bulletin` set — the map choropleth's rows), highest level first, unrated CORE resorts in a final "No bulletin" row. With no CORE region rated today it says "No avalanche bulletins today" and lists the CORE resorts A–Z with their lift ranges — no season aggregate. Then every ski resort by canton (most resorts first, names from `apps/regions/cantons.py`), then the touring areas. Emits a schema.org `CollectionPage` / `ItemList`; linked from the homepage's weather card, every resort page, the sitemap and `llms.txt`. |
| `/resorts/<slug>/` | `resort_detail` | A stand-alone page about the resort (SNOW-1627, to the design signed off on 6 Dec 2026): a breadcrumb (Resorts › country › area, to the `/resorts/` index's `#country-…` / `#area-…` headings), a mono eyebrow, the name with round Save and Share icons, and a lede — the curated write-up, or a sentence built from the facts naming the area, the elevation range and the bulletin that covers it — which is also the meta description. Then "At a glance" (elevation, lifts, pistes, season; a dash for a missing fact), "On the map" (a still map on the pin, linking to `/map/?resort=<slug>`; pinned resorts only), "About <name>" (operator, other names, website; never the staff notes), "Conditions · <day>" (the region row with the region's level, then the forecast), "Resorts nearby" (up to four within 40 km, each with its region's level today) and a sources line with "All resorts in <area>". JSON-LD: SkiResort (with `description`) and BreadcrumbList. The conditions are `_resort_conditions.html`, which the map's resort sheet renders too ([why](decisions/the-sheet-is-the-page.md)). Keyed on `Resort.slug` (SNOW-796); `/resorts/<id>/<slug>/` 301s. |
| `/resorts/<slug>/<YYYY-MM-DD>/` | `resort_detail` (`resort_date`) | The resort page on that day (SNOW-1164), so it can match the map's sheet: the bulletin card, problems and forecast read that day. Today's dated URL 302s to the bare one; every other day is `noindex`; a malformed date 404s. |
| `/offline/` | `offline_page` | What this device holds offline — the content report, the reset control and the sync log. Public since SNOW-930 ([`decisions/what-this-device-holds-is-a-public-page.md`](decisions/what-this-device-holds-is-a-public-page.md)). |
| `/favourites/<uuid>/` | redirect | Permanent 301 to the pin's weather page (SNOW-800); 404 for a pin with no location, and for a non-owner. |
| `/observations/` | redirect | Permanent 301 to `/map/?panel=reports` — the map with the reports sheet open (SNOW-804). |
| `/routes/s/<token>/` | `routes.views.share_redirect` | A route's share link: follows the token onto the map, where the route is drawn like any other until the recipient claims it from its panel ([`decisions/route-share-pending-claim-in-session.md`](decisions/route-share-pending-claim-in-session.md)). |
| `/trips/` | `trips.views.trip_list` | **The reader's own trips**, upcoming and past (SNOW-823). Scoped by participation, split against the trip's own date, and a trip dated today counts as upcoming. A LIST PAGE, which is an exception to [two-documents-and-a-map](decisions/two-documents-and-a-map.md) and argued there: a route and a favourite are indexed spatially and the map is that index, a trip is indexed temporally and the map has no index for that. Upcoming trips are CARDS carrying the day and time, the note, the distance/ascent/descent trio and the meeting point; past ones are rows on the subtle surface (SNOW-848). The header's "New trip" points at `/map/?panel=routes`, because a trip is planned from a route and `/trips/new/` 404s without one. Unpaginated; behind auth. |
| `/trips/new/` | `trips.views.trip_new` | The authoring form for a trip planned from one of your own routes, named by `?route=<uuid>` (SNOW-820). A page rather than a fragment in the map's routes panel, whose body is re-cloned on every open. Since SNOW-1215: the route card first (name, meta line, the route panel's profile, Change → `/map/?panel=routes`), then 1 When (five day tiles plus Other, each showing the route region's danger level when a bulletin rated that day), 2 Where you meet, 3 Details, and a footer reading the plan back ([the-plan-page-reads-like-the-map](decisions/the-plan-page-reads-like-the-map.md)). Anonymous visitors redirect to sign-in. |
| `/trips/s/<token>/` | `trips.views.trip_share_page` | **The page behind a trip's share link** (SNOW-821). Public, rate-limited on the (token, IP) key, `Cache-Control: no-store`. Since SNOW-1584 it renders the trip's own page (`trips/trip.html`) with `public_view`: the meeting card, trip notes, observations and the route or recorded timeline, every action stripped and no trip uuid in its HTML for a reader not on the trip; Join this trip, or a sign-in link. A link lasts until the end of the day after the trip, or 24 hours from a share made on the day or later ([why](decisions/a-trip-link-lasts-until-the-day-after.md)); unknown, rotated and expired tokens are one 404. Emits the full sharing set AND `noindex` — unfurling as a card is the point of the link, being findable in search would defeat the token, and `Disallow: /trips/` in robots.txt would block the unfurlers themselves. |
| `/trips/<uuid>/` | `trips.views.trip_detail` | **One trip's own page** — since SNOW-1584 the title row with its "…" menu, then the meeting card (with the meeting note), Trip notes, Observations and the route or the recorded timeline, for a plan and a trip alike; before that, the organiser's attribution, the organiser's note, the day and meeting time and point, the route drawn with a marker, the figures and the elevation profile (SNOW-820/822/845). Since SNOW-1216 the route card names the route over its meta line (with the duration) and draws the map's route profile, which scrubs a dot along the line; the details card's figures row is gone, and the card gains a danger line ("Considerable (3) in … for Sunday · Read the bulletin →") only on a day a bulletin rated ([the-plan-page-reads-like-the-map](decisions/the-plan-page-reads-like-the-map.md)). Scoped by PARTICIPATION, so everyone who has saved the trip gets it and the controls are what differ; somebody holding the link who has not saved it gets 404 here and the same page, stripped of its actions, at the share URL instead, because the uuid keys the participant-scoped endpoints. **No roster since SNOW-848** — no count, no names, no going state: nobody sees who else holds a trip. A page, not a redirect into the map, because a trip is authored to be sent ([why](decisions/two-documents-and-a-map.md)). |
| `/how-to-read-a-bulletin/` | `how_to_read_bulletin` | Domain primer for readers. |
| `/forecast-accuracy/` | `forecast_accuracy` | How accurate snow forecasts are (SNOW-1797): a dated December 2026 snapshot in two charts, linked from "Snow this week" on the resort and scan pages. Static markup until measured snow drives it. |
| `/help/` | `help_page` | Help, including the PWA/offline sections. |
| `/compare/` | `compare` | Public comparison of the avalanche apps in this category, including ours (SNOW-836). Prose is authored in the template; the feature matrix is data in `apps/public/competitor_matrix.py`. |
| `/examples/random/` | `examples_random` | A sample bulletin; `/random/` is a deprecated redirect to it. |
| `/examples/category/<danger_level>/` | `examples_category` | A sample bulletin at a given danger level. |
| `/s/<token>/` | `share_redirect` | Short share links. |
| `/privacy/`, `/terms/`, `/terms-of-service/`, `/colophon/` | static pages | Legal and attribution. |

The account menu in `includes/nav.html` links `/trips/` alongside Settings
and Sign out. That is not a fourth saved-thing list: SNOW-803 removed three
lists of MAP OBJECTS, and a trip is not one — see the amendment in
[two-documents-and-a-map](decisions/two-documents-and-a-map.md).

Account routes (`/account/…` — settings, register, verify, setup, sign-in,
change-email, WebAuthn, push) are documented in
[`docs/accounts.md`](accounts.md). `/account/`, `/account/favourites/`,
`/account/observations/` and `/account/routes/` are permanent redirects into
the map's sheets (SNOW-802/803); `/account/settings/` is the one account
page.

## Staff-only routes

Mounted unconditionally and **staff-gated in the view** — these are not behind
a `DEBUG` check, so they exist in production and must stay staff-only.

| Route | Purpose |
|-------|---------|
| `/_components/` | Component library — the canonical design-system reference ([`docs/design-system.md`](design-system.md)). |
| `/_sw-version/` | Deployed `CACHE_VERSION` / `APP_VERSION` vs the live service-worker version ([`docs/offline-map.md`](offline-map.md)). |
| `/_push-demo/` | Web Push smoke test ([`docs/push-notifications.md`](push-notifications.md)). |
| `/_icon-sets/` | The candidate weather icon sets side by side, kept for comparison ([`docs/weather-surfaces.md`](weather-surfaces.md)). |
| `/_errors/<kind>/` | Each error page (`400`, `403`, `csrf`, `404`, `500`) as its handler renders it, with the real status. The handlers never run with `DEBUG` on, so this is the only way to see them in development ([`docs/error-pages.md`](error-pages.md), SNOW-1151). |
| `/_route-terrain/<uuid>/` | One route's slope angle, aspect, track bearing, boundary heights and signed along-track gradient per 25 m segment, with the segments each gradient was smoothed over. The same rows as a CSV (`?format=csv`) and as JSON (`?format=json`, kept for scripts; the route panel's terrain data reads the owner-scoped `routes:terrain` instead, SNOW-1146). Linked from the Route admin. Service: `track/terrain_detail.py` (SNOW-1020). |
| `/_briefing/<slug>/<date>/` | The day's social briefing for one resort: its four Instagram slides scaled down, each linked at full size, and the caption to copy. "No bulletin for this day" when the region has none. Its slides are served publicly at `/social/briefing/<slug>/<date>/<n>/` (1080 × 1350, noindex, unlinked) for the screenshot job ([`docs/decisions/the-social-briefing-is-templated.md`](decisions/the-social-briefing-is-templated.md), SNOW-1630). |

## HTMX partial routes

Fragment endpoints return an inner HTML snippet, not a full page, and are
guarded by `require_htmx` (a plain HTTP request gets a 400 — invariant 4 in
[`AGENTS.md`](../AGENTS.md)). They live under a `partials/` prefix:

- `/partials/region-sheet/<region_id>/` — the phone region sheet's body, opened by any region selection on a phone (SNOW-1098, `apps/map/region_sheet.py`)
- `/partials/place-sheet/resort/<slug>/` and `/partials/place-sheet/favourite/<uuid>/` — the phone place sheet's body, opened by a resort-pin or saved-pin tap on a phone; the favourite one is owner-only, a 404 for anyone else (SNOW-1100, `apps/map/place_sheet.py`)
- `/partials/avalanche-panel/?d=<date>` — Your regions, under the switches of the phone's Avalanche panel: one row per followed region with the day's danger; with no `?d` it is today's, named in `HX-Trigger`; `private, no-store` (SNOW-1751, `apps/public/avalanche_panel.py`)
- `/partials/weather-panel/?d=<date>` — the phone's Weather panel under its switch: Across the Alps and the reader's own places, `private, no-store` (SNOW-1750, `apps/map/weather_panel.py`)
- `/partials/report/`, `/partials/report/form/`, `/partials/report/list/`,
  `/partials/report/<uuid>/delete/` — field-report submission, the
  reporter's own list, and delete
- `/favourites/partials/…` — create, rename, delete, resort create and
  toggle, region pin toggle (SNOW-802), card, list (places) and `regions/`
  (region pins, SNOW-814)
- `/routes/partials/…` — create (multipart GPX upload), rename, delete, list,
  and `share/<token>/claim/` (SNOW-764, the recipient saving a shared route).
  Every list endpoint has one shape, the map sheet's (SNOW-803 retired the
  account-page variants); the surface that reaches these is open to every
  visitor and its contents to every signed-in one
  ([`docs/map-and-api.md`](map-and-api.md))
- `/trips/partials/…` — create, edit, delete, join, leave (SNOW-819) and
  attach-recording (Add to, SNOW-1568). Join is addressed by share TOKEN
  and leave by uuid: holding a live link is the whole access rule for
  joining, and a non-participant must never be handed the uuid. **`join`
  and `leave` are "Join this trip" and "Leave this trip" to a reader**, as
  the endpoint names say (SNOW-848 had called them Save and Remove; Join
  came back on 29 Nov 2026). A trip is saved whole: SNOW-1738 deleted
  `save-route`, its share-token twin and `save-recorded-route` (Save to my
  routes), which now 404. The trip PAGES
  sit outside this prefix because they are navigations, and so do
  `/trips/<uuid>/share/` and `/trips/<uuid>/track-share/`, which answer
  JSON to a plain `fetch()` for the native share sheet (SNOW-1584 removed
  both `.../revoke/` endpoints with Stop sharing); only the writes above are
  fragments, so an invalid submission can come back as the form with its
  errors
- `/downloads/partials/…` — sync, rename, forget: an account's offline
  area definitions (SNOW-749)
- `/partials/_components/<slug>/` — component-library panels

## Non-HTML routes

`/api/…` JSON endpoints ([`docs/map-and-api.md`](map-and-api.md) for the
map's; `/api/version` and `/api/sw-config` in [`docs/offline-map.md`](offline-map.md);
`/api/bulletins/<id>/`, `/api/bulletins/<id>.caaml.json` and
`/api/bulletins/share/` for the bulletin page),
`/api/mcp/` ([`docs/mcp-server.md`](mcp-server.md)) and its OAuth server —
`/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server`,
`/oauth/authorize/`, `token/`, `register/`, `revoke/` ([`docs/oauth.md`](oauth.md)),
`/api/telemetry` ([`docs/telemetry-pipeline.md`](telemetry-pipeline.md)),
`/favourites/favourites.geojson`, `/routes/routes.geojson`,
`/routes/<uuid>/share/`, `/routes/<uuid>/terrain.json` (SNOW-1146),
`/trips/<uuid>/route.geojson` and `/trips/s/<token>/route.geojson`,
`/downloads/areas.json`, `/<country>/feed.rss` (per-country RSS, SNOW-396),
`/messages/` (the site-banner dismissal endpoint, [`docs/site-banners.md`](site-banners.md)),
`/csp/` (the CSP report receiver), plus the PWA and crawler surface served from
`config/urls.py`: `/sw.js`, `/sw-kill.js`, `/manifest.webmanifest`,
`/robots.txt`, `/sitemap.xml`, `/llms.txt`,
`/llms-full.txt`, `/favicon.ico`, and the `/livez` + `/healthz` probes
([`docs/deployment.md`](deployment.md)). Under `DEBUG` only, `config/urls.py`
also mounts the SLF and ALBINA replay mirrors at `/dev/slf-mirror/` and
`/dev/albina-mirror/`.

`/sitemap.xml` is a sitemap index of three files (SNOW-1178), defined in
[`apps/public/sitemaps.py`](../apps/public/sitemaps.py) as `SITEMAP_FILES`:
`/sitemap-main.xml` (the `static` and `locations` sections),
`/sitemap-regions.xml` (`bulletins`) and `/sitemap-resorts.xml` (`resorts`).
The four sections: `bulletins` (every region that has ever had a bulletin, at its evergreen
URL, year-round; SNOW-1121), `resorts`
(every resort page), `locations` (every *named* public location's weather
page — never a centroid, never a favourite's pin; SNOW-799) and `static`
(the homepage, the map, both guides, `/compare/`, and the three legal pages —
privacy, terms of service, colophon; `/terms/` is a redirect). SNOW-676 added `resorts`
and `static` — until then the sitemap was the bulletin section alone, which
left the resort pages invisible to search and made the whole file *empty*
out of season, when no bulletin is valid today. The bulletin section itself
stayed empty out of season until SNOW-1121, because it listed only today's
regions. Deliberately absent, with
the reasoning in the module: `/examples/…` (serves a random bulletin per
request), redirects (`/observations/` is one now), staff-only routes, and
anything `Disallow`ed in robots.txt.

Each file is served by `serve_sitemap`, not Django's `sitemap` view: the
rendered document is cached for its own lifetime and sent with a matching
`Cache-Control: public, max-age=…` — regions an hour (they move with every
bulletin), main six hours, resorts a day; the index, which runs no query, a
day at the edge. A crawler's fetch is one cache read. Each section's query
selects only the columns its URL and `lastmod` read — the bulletin section
aggregates over every bulletin ever issued, and when it also selected the
region polygons the single sitemap took ~3 s.

## Page metadata

Every template extending `public/base.html` must override
`{% block page_meta %}` exactly once, or opt out explicitly with `sharing=False`
plus a reason.

`tests/public/test_page_meta.py` checks that rule, **but it does not walk the
URL conf** — this file used to say it did, and it never has. The module works
off two hand-maintained fixture dicts, `sharing_pages` and `opted_out_pages`,
and a page in neither is not tested at all rather than failed. So adding a
route here does **not** force a metadata decision on its own: **add the new
page to one of those two dicts by hand**, or nothing checks it. A page
addressed by a token or a uuid needs a factory-minted URL to be listed, the way
`resort` and `bulletin` already are.

See
[`docs/decisions/page-metadata-is-explicit-or-opted-out.md`](decisions/page-metadata-is-explicit-or-opted-out.md).

---

## Historical: the AI-generated summary design (superseded)

The original design for this site rendered an **AI-generated summary** of each
bulletin rather than the bulletin itself: a home route that redirected to a
random region, a single bulletin-viewer route, and a summary payload shaped
like this:

`overallVerdict` (GO / CAUTION / AVOID), `verdictColour`, `dangerLevel`,
`summary`, `outlook`, activity ratings (`onPiste`, `offPiste`, `skiTouring`,
each `{rating, notes}`), `keyHazards[]`, `bestBets[]`, and a structured
`weather` object (`summitTemp`, `midTemp`, `resortTemp`, `freezingLevel`,
`wind`, `visibility`, `newSnow24h`, `baseDepth`).

**None of these fields exist in the codebase.** The pipeline stores normalised
CAAML v6 and renders it through the versioned render model
([`docs/render-model.md`](render-model.md)); where a summary field had a
CAAML-derivable equivalent it was derived, and sections with no available data
are omitted from the template context so the template hides them. The module
docstring of [`apps/public/views.py`](../apps/public/views.py) still points here
to explain that gap — that reference is the reason this section is retained.

The prototype's visual identity (warm earth tones, Playfair Display headings,
a 780px centred column) is likewise retired. The site is built with Tailwind v4
design tokens; the canonical reference is the component library at
`/_components/` and [`docs/design-system.md`](design-system.md). DM Sans and
DM Mono survive from that palette and are still the body and label faces
(`src/css/main.css`).
