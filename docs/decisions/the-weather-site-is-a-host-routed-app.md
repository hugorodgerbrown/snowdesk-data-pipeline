---
name: the-weather-site-is-a-host-routed-app
description: Staff storm page weather.snowdesk.info — apps/weather_site, WEATHER_HOST, /storms/ on staging, SVG map, rules-written narrative
status: current
last-reviewed: 2026-12-11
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
  `config/settings/staging.py`) serves the same routes at `/storms/`
  through `apps.weather_site.prefixed_urls`. The path is not `/weather/`,
  because the main site's `/weather/<id>/` is a place's forecast.
- **Staff only, and hidden.** Anyone who is not staff gets the not-found
  page, not a sign-in redirect, so the page does not admit it exists.
  Every routed response carries `X-Robots-Tag: noindex, nofollow`, and the
  host's `robots.txt` disallows everything.

**Why.**

- **The same smallest addition as the explorer.** One middleware and one
  setting. No second service to deploy for one staff page.
- **The map is drawn on the server, as an inline SVG**, not with MapLibre.
  It is about 740 dots on a pale ground of avalanche regions: no tiles, no
  map library, and it renders in pytest. Every day of the run is drawn
  into the page at once, each day's dots and wind in a hidden layer, and
  `static/js/storm_days.js` shows another day with no request (SNOW-1661;
  an htmx swap per day refetched the run and 780 KB of unchanging borders
  each tap). Each day link is also a plain link to that day's page.
- **The words come from fixed rules**
  (`apps/weather_site/services/narrative.py`), and every figure comes
  straight from the run. Hugo, 10 Dec 2026: rules first; Claude-written
  text on the daily schedule follows (SNOW-1656), and the rules stay as its
  fallback and its number check.

**Consequences.**

- Its templates resolve no main-site URL name; it has its own slim shell,
  `templates/weather_site/base.html`. `csp.urls` is repeated in its URL
  conf, as the explorer's is, because django-csp-plus reverses it on every
  response.
- The run's story is cached (`cached_story`), keyed on the run's record
  and storm counts, their newest change and the newest run, so it is built
  once per state of the data, not per visit.
- A run is shown only once it is complete: at least 90% of grid points
  have a lead-1 record. Otherwise a fetch still landing at 05:30 UTC would
  show half a map. An asked-for run (`?run=`) is shown as it stands.
- Production serves nothing until `WEATHER_HOST` is set. The steps are in
  [`deployment.md`](../deployment.md#weather-host-weathersnowdeskinfo).
- Staging shows production's runs, copied by the nightly reference-data
  pull (SNOW-1657).
