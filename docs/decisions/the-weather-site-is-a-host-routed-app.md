---
name: the-weather-site-is-a-host-routed-app
description: Weather page at /weather/ — apps/weather_site, weather_page flag, weather.snowdesk.info redirect, WEATHER_SITE_AT_PATH, MapLibre map
status: current
last-reviewed: 2026-12-20
---

# The weather site is a host-routed app (SNOW-1655)

**Decision.** weather.snowdesk.info is `apps/weather_site`, an app with no
models, served by the same web service as snowdesk.info and routed by host
exactly as the GPX Explorer is
([`the-explorer-is-a-host-routed-app.md`](the-explorer-is-a-host-routed-app.md)).

- `WeatherHostMiddleware` sits after `AdminHostMiddleware`, before
  `CommonMiddleware`. A request whose host is `WEATHER_HOST` gets
  `request.urlconf = "apps.weather_site.urls"`. Health-check paths are
  never swapped.
- Staging has no host for it. `WEATHER_SITE_AT_PATH` (on in
  `config/settings/staging.py`) serves the same routes at `/weather/`
  through `apps.weather_site.prefixed_urls` (SNOW-1705; Hugo, 20 Dec
  2026). The main site's `/weather/<id>/` is a place's forecast, so the
  middleware claims only the page's own paths (`WEATHER_SITE_PAGES`,
  `WEATHER_SITE_PREFIXES`): a place id is an int or 11 characters, never
  one of them. Until SNOW-1705 the page was at `/storms/`, which now
  answers a 301 to the same path under `/weather/`.
- **Staff only, and hidden.** Anyone who is not staff gets the not-found
  page, not a sign-in redirect, so the page does not admit it exists.
  Every routed response carries `X-Robots-Tag: noindex, nofollow`, and the
  host's `robots.txt` disallows everything.

**Why.**

- **The same smallest addition as the explorer.** One middleware and one
  setting. No second service to deploy for one staff page.
- **The map is MapLibre on swisstopo's winter basemap** (SNOW-1665), with
  pan and zoom. Until then it was an inline SVG drawn on the server, about
  740 dots on a pale ground of avalanche regions. Hugo chose the winter
  tiles on 12 Dec 2026: the SVG had no relief and no towns to read a storm
  against, and nothing to zoom on a phone. The page is built the way the
  GPX Explorer and the resort page's map card build theirs: the winter
  style carried past the Swiss border by `map_beyond_switzerland.js`, and
  the credits folded by `explorer_core.collapseAttribution`. The weather
  site imports `apps.public.map_shared` for that, and nothing from
  `apps.map`.
- **The server builds GeoJSON, the browser draws it.**
  `apps/weather_site/services/map_layers.py` turns the run into each day's
  dots (the storm regions' outlines and labels went on 20 Dec 2026: Hugo
  found them not useful), the L4 borders (always
  drawn, no switches; Hugo, 12 Dec 2026; cached per process) and the bounds of the drawn points; the page embeds
  them with `json_script`, so there is no new URL, and
  `static/js/storm_map.js` draws them. The basemap draws the national
  borders, so the SVG's merged national border went with it.
- **Every day is in the page at once.** All the dots are in one layer,
  filtered by day, and each day's wind line and wind arrows sit in a
  hidden element; `static/js/storm_days.js` shows another day with no
  request (SNOW-1661; an htmx swap per day refetched the run and 780 KB of
  unchanging borders each tap) and leaves the camera where the reader put
  it. The arrows are a screen-space SVG over the map, along its upwind
  edges. Each day link is also a plain link to that day's page.
- **The timeline fetches the hours once, on first use** (SNOW-1693). The
  week's hours are too big to embed (about 0.5–0.8 MB raw, 60–100 KB
  gzipped), and most visits never play them, so the page stays as it was
  and `static/js/storm_timeline.js` fetches `hours.json?run=` the first
  time Play or the scrubber is touched. It was the app's first JSON route, in
  `page_patterns` so it is reversed for the host and `/weather/` alike,
  staff only and gzipped. `services/hours.py` builds it from each point's
  `GridHourly` row: one time axis and each point's rolling 24-hour snow
  per hour, summed then rounded once as `summarise_hours` rounds a day, so
  a day's 23:00 equals its record and its band. `GridHourly` holds each
  point's latest run only, so the timeline shows on the latest complete
  run alone, and only while at least 90% of points hold the run's hours
  (staging is fed none, so shows none). The JSON answers 404 on the same
  rule, and once a newer run replaces the page's; the script then turns
  its controls off. The day-based parts follow the hour through
  `storm_days.js`'s own `show`, so there is one path for a day change.
- **The wind is a second JSON route, fetched on the Wind switch**
  (SNOW-1695). `wind.json?run=` sits beside `hours.json` under the same
  guards (staff, the latest complete run, coverage), so `hours.json` keeps
  its size and a visit that never turns Wind on fetches nothing more.
  `services/wind.py` sends each point's 700 hPa wind as integer u/v per
  hour, null where missing so missing wind is never drawn calm.
  `static/js/storm_wind.js` interpolates it client-side onto a 0.25°
  lattice once per load and draws particles on a plain 2D canvas over the
  MapLibre canvas, pointer-events none: no custom MapLibre layer and no new
  dependency. It follows the timeline's `storm-timeline:hour` event.
- **The words come from fixed rules**
  (`apps/weather_site/services/narrative.py`), and every figure comes
  straight from the run. Hugo, 10 Dec 2026: rules first; Claude-written
  text on the daily schedule follows (SNOW-1656), and the rules stay as its
  fallback and its number check.

**Consequences.**

- The map root carries `.map-surface-light`
  ([`the-map-surface-stays-light.md`](the-map-surface-stays-light.md)): in
  dark mode the card goes dark but the dots keep the light palette, which
  `storm_map.js` reads off that element. There is no `<noscript>` map.
- The page adds no CSP origin: the swisstopo, OpenFreeMap and DEM origins
  are already in `csp_defaults`, and a view test checks the page's header
  names them.
- Its templates resolve no main-site URL name; it has its own slim shell,
  `templates/weather_site/base.html`. Since SNOW-1690 the view is
  `weather_page` and its templates `weather_page.html`, `_weather_map.html`
  and `_band_card.html`, one card per climate band
  ([`the-weather-page-summarises-by-climate-band.md`](the-weather-page-summarises-by-climate-band.md));
  the path is `/weather/` on staging. `csp.urls` is repeated in its URL
  conf, as the explorer's is, because django-csp-plus reverses it on every
  response.
- The run's story is cached (`cached_story`), keyed on the run's record
  and storm counts, their newest change and the newest run, so it is built
  once per state of the data, not per visit.
- A run is shown only once it is complete: at least 90% of grid points
  have a lead-1 record. Otherwise a fetch still landing at 05:30 UTC would
  show half a map. An asked-for run (`?run=`) is shown as it stands.
- Production served nothing until `WEATHER_HOST` was set; since SNOW-1707
  it serves `/weather/` and the host redirects there. The steps are in
  [`deployment.md`](../deployment.md#weather-host-weathersnowdeskinfo).
- Staging shows production's runs, copied by the nightly reference-data
  pull (SNOW-1657).

## Addendum, 20 Dec 2026: a public path behind a flag (SNOW-1707)

Hugo asked for the page to open beyond staff. Production now serves it at
snowdesk.info/weather/, as staging does: `WEATHER_SITE_AT_PATH` is on in
`config/settings/production.py`, and staging inherits it.

- **Who sees it.** Staff always. Anyone else, signed in or not, only while
  the `weather_page` waffle flag is on for them; otherwise the not-found
  page, as before (`_require_access` in `apps/weather_site/views.py`). The
  flag starts on for staff only, so nothing changes for readers until it
  is widened in the admin ([`feature-flags.md`](../feature-flags.md)).
- **"Forecast from" stays staff-only.** A reader who is not staff always
  reads the latest complete run: `?run=` is ignored for them, the run
  arrows are not rendered, and `hours.json` / `wind.json` answer only for
  the latest run, as they already did for staff.
- **The host redirects.** weather.snowdesk.info answers a 301 to the same
  path and query under `SITE_BASE_URL` + `/weather/`
  (`host_redirect` in `apps/weather_site/middleware.py`), so old links
  land. Its health checks are not redirected, and its `robots.txt` keeps
  its own disallow-all answer. With `WEATHER_SITE_AT_PATH` off the host
  routes as before.
- **Still never indexed.** Every routed response keeps
  `X-Robots-Tag: noindex, nofollow` while the page is flagged. A place's
  forecast at `/weather/<id>/` is the main site's and is unchanged.
